#!/usr/bin/env python3
"""
Mapillary-Audited Wave 2 NYC Kit-of-Parts Builder (+12 Full-Map Photogrammetry PBR Modules)
- Builds the 12 missing assets discovered across the 31-page Mapillary sweep.
- Automatically combines with build_nyc_kit.py (12 core) and build_nyc_kit_full.py (12 transit)
  when present -> up to 36 real-scale (1:1 meter, Y-up) .glb modules in assets/kit_of_parts/.
- Reuses your cached Poly Haven CC0 photogrammetry textures in assets/textures_pbr/.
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

try:
    import build_nyc_kit_full as full_kit  # noqa: E402
    HAS_FULL_KIT = True
except ImportError:
    HAS_FULL_KIT = False

MeshBuilder = base_kit.MeshBuilder
Vec3 = Tuple[float, float, float]


# ---------------------------------------------------------------------------
# Expanded Photogrammetry PBR Material Catalog
# ---------------------------------------------------------------------------

def build_wave2_materials(ph_tex: Dict[str, Dict[str, bytes]], cache_dir: Path) -> Dict[str, dict]:
    if HAS_FULL_KIT:
        mats = full_kit.build_full_material_catalog(ph_tex, cache_dir)
    else:
        mats = base_kit.build_material_catalog(ph_tex, cache_dir)

    def scanned(tex_id: str, tint: List[float], rough: float, metal: float, nscale: float = 0.6, keep_albedo: bool = False) -> dict:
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

    # Guarantee v3 neutral-metal & brownstone fixes even without build_nyc_kit_full.py
    mats["brownstone"] = scanned("plastered_wall", [0.29, 0.165, 0.125, 1.0], 0.95, 0.0, 0.70, keep_albedo=True)
    mats["brownstone_dark"] = scanned("plastered_wall", [0.19, 0.105, 0.080, 1.0], 0.98, 0.0, 0.80, keep_albedo=True)
    mats["galvanized_steel"] = scanned("blue_metal_plate", [0.58, 0.60, 0.62, 1.0], 0.50, 0.88, 0.55)
    mats["aluminum"] = scanned("blue_metal_plate", [0.76, 0.78, 0.80, 1.0], 0.34, 0.92, 0.35)
    mats["window_frame"] = scanned("blue_metal_plate", [0.06, 0.065, 0.07, 1.0], 0.58, 0.40, 0.40)
    mats["hoop_orange"] = scanned("blue_metal_plate", [0.85, 0.16, 0.02, 1.0], 0.42, 0.35, 0.45)
    mats["backboard_white"] = scanned("blue_metal_plate", [0.82, 0.82, 0.79, 1.0], 0.50, 0.15, 0.40)
    mats["ac_beige"] = scanned("blue_metal_plate", [0.64, 0.61, 0.54, 1.0], 0.64, 0.15, 0.45)

    # New Wave 2 photogrammetry-backed NYC materials
    mats["vinyl_siding_white"] = scanned("corrugated_iron", [0.80, 0.81, 0.79, 1.0], 0.65, 0.05, 0.50)
    mats["vinyl_siding_teal"] = scanned("corrugated_iron", [0.13, 0.25, 0.24, 1.0], 0.68, 0.05, 0.50)
    mats["roof_shingle"] = scanned("asphalt_07", [0.18, 0.18, 0.19, 1.0], 0.92, 0.0, 1.10, keep_albedo=True)
    mats["modern_panel_dark"] = scanned("concrete_slab_wall", [0.11, 0.12, 0.14, 1.0], 0.48, 0.45, 0.45)
    mats["creosote_wood"] = scanned("wood_plank_wall", [0.32, 0.24, 0.18, 1.0], 0.92, 0.0, 1.20, keep_albedo=True)
    mats["fieldstone"] = scanned("concrete_slab_wall", [0.46, 0.45, 0.42, 1.0], 0.95, 0.0, 1.35, keep_albedo=True)
    mats["highway_green"] = scanned("blue_metal_plate", [0.025, 0.26, 0.11, 1.0], 0.38, 0.25, 0.25)
    mats["safety_orange"] = scanned("blue_metal_plate", [0.92, 0.22, 0.02, 1.0], 0.42, 0.10, 0.30)
    mats["citibike_blue"] = scanned("blue_metal_plate", [0.04, 0.30, 0.72, 1.0], 0.34, 0.50, 0.30)
    mats["stop_red"] = scanned("blue_metal_plate", [0.76, 0.04, 0.04, 1.0], 0.36, 0.20, 0.25)
    mats["gas_green"] = scanned("blue_metal_plate", [0.02, 0.38, 0.14, 1.0], 0.32, 0.35, 0.25)
    mats["flag_red"] = scanned("plastered_wall", [0.68, 0.08, 0.10, 1.0], 0.88, 0.0, 0.30)
    mats["flag_blue"] = scanned("plastered_wall", [0.07, 0.13, 0.34, 1.0], 0.88, 0.0, 0.30)
    mats["white_trim"] = scanned("blue_metal_plate", [0.85, 0.85, 0.83, 1.0], 0.45, 0.15, 0.25)
    mats["kiosk_screen"] = {
        "baseColorFactor": [0.16, 0.48, 0.88, 1.0],
        "metallicFactor": 0.10,
        "roughnessFactor": 0.15,
        "emissiveFactor": [0.14, 0.42, 0.78],
    }
    return mats


# ---------------------------------------------------------------------------
# 12 Mapillary-Audited Wave 2 NYC Architectural & Streetscape Modules
# ---------------------------------------------------------------------------

def build_detached_gable_house_front() -> MeshBuilder:
    m = MeshBuilder("detached_gable_house_front")
    # Classic Canarsie / Queens / Staten Island 2-story vinyl-sided gable house facade + covered porch
    W, base_h, wall_h, peak_h = 5.40, 0.95, 5.75, 7.65
    # Raised concrete foundation + 2-story vinyl-sided facade wall
    m.add_box(-W / 2, 0.0, -0.35, W / 2, base_h, 0.05, "concrete")
    m.add_box(-W / 2, base_h, -0.35, W / 2, wall_h, 0.02, "vinyl_siding_teal", uv_scale=0.65)
    # Corner white vinyl trim boards
    for sx in (-W / 2, W / 2 - 0.12):
        m.add_box(sx, base_h, -0.02, sx + 0.12, wall_h, 0.06, "white_trim")
    # Pitched gable triangle + overhanging shingled roof eaves
    m.add_tri((-W / 2, wall_h, 0.02), (W / 2, wall_h, 0.02), (0.0, peak_h, 0.02), "vinyl_siding_teal")
    m.add_tri((W / 2, wall_h, -0.35), (-W / 2, wall_h, -0.35), (0.0, peak_h, -0.35), "vinyl_siding_teal")
    # Left & right sloped roof rakes
    m.add_quad((-W / 2 - 0.35, wall_h - 0.18, 0.38), (0.0, peak_h + 0.12, 0.38), (0.0, peak_h + 0.12, -0.45), (-W / 2 - 0.35, wall_h - 0.18, -0.45), "roof_shingle")
    m.add_quad((0.0, peak_h + 0.12, 0.38), (W / 2 + 0.35, wall_h - 0.18, 0.38), (W / 2 + 0.35, wall_h - 0.18, -0.45), (0.0, peak_h + 0.12, -0.45), "roof_shingle")
    # White fascia trim along gable peak
    m.add_strut((-W / 2 - 0.35, wall_h - 0.20, 0.38), (0.0, peak_h + 0.10, 0.38), 0.07, 4, "white_trim")
    m.add_strut((0.0, peak_h + 0.10, 0.38), (W / 2 + 0.35, wall_h - 0.20, 0.38), 0.07, 4, "white_trim")

    # 2nd-floor triple bay window + attic gable window + 1st-floor window & entry door
    for wx0, wx1, wy0, wy1 in (
        (-1.85, -0.75, 3.65, 5.15), (-0.65, 0.65, 3.65, 5.15), (0.75, 1.85, 3.65, 5.15),
        (-0.55, 0.55, 6.05, 6.90), (0.25, 1.85, 1.55, 2.95),
    ):
        m.add_box(wx0 - 0.07, wy0 - 0.07, 0.01, wx1 + 0.07, wy1 + 0.07, 0.07, "white_trim")
        m.add_quad((wx0, wy0, 0.075), (wx1, wy0, 0.075), (wx1, wy1, 0.075), (wx0, wy1, 0.075), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
        m.add_box(wx0, (wy0 + wy1) * 0.5 - 0.025, 0.07, wx1, (wy0 + wy1) * 0.5 + 0.025, 0.09, "white_trim")
    # Front door on left porch side
    m.add_box(-1.85, base_h + 0.02, 0.01, -0.85, base_h + 2.12, 0.08, "white_trim")
    m.add_box(-1.76, base_h + 0.06, 0.04, -0.94, base_h + 2.04, 0.10, "window_frame")

    # Covered front porch deck, 4 concrete steps, iron stair rails, white columns & sloped porch roof
    pd = 1.65
    m.add_box(-W / 2, 0.0, 0.05, W / 2, base_h, pd, "concrete")
    for s in range(4):
        sy = base_h - s * (base_h / 4.0)
        sz0 = pd + s * 0.28
        m.add_box(-2.05, 0.0, sz0, -0.65, sy, sz0 + 0.28, "concrete")
    for rx in (-2.05, -0.65):
        m.add_strut((rx, base_h + 0.85, pd), (rx, 0.85, pd + 1.12), 0.018, 6, "wrought_iron")
        m.add_strut((rx, 0.0, pd + 1.12), (rx, 0.85, pd + 1.12), 0.02, 6, "wrought_iron")
    # Porch iron balustrade across right half + 3 white square columns + shingled porch awning roof
    m.add_box(-0.62, base_h + 0.82, pd - 0.08, W / 2 - 0.12, base_h + 0.86, pd - 0.04, "wrought_iron")
    for p in range(12):
        px = -0.52 + p * ((W / 2 - 0.20 + 0.52) / 11.0)
        m.add_box(px - 0.01, base_h, pd - 0.07, px + 0.01, base_h + 0.84, pd - 0.05, "wrought_iron")
    for cx in (-W / 2 + 0.18, -0.58, W / 2 - 0.18):
        m.add_box(cx - 0.07, base_h, pd - 0.16, cx + 0.07, 3.25, pd - 0.02, "white_trim")
    m.add_sloped_prism(-W / 2 - 0.14, W / 2 + 0.14, 0.02, pd + 0.22, 3.60, 3.22, 3.74, 3.34, "roof_shingle")
    m.add_box(-W / 2 - 0.15, 3.16, pd + 0.16, W / 2 + 0.15, 3.28, pd + 0.24, "white_trim")
    return m


def build_canarsie_arched_brick_gate() -> MeshBuilder:
    m = MeshBuilder("canarsie_arched_brick_gate")
    # Iconic Canarsie brick-pier front wall with limestone pyramid caps & arched wrought-iron driveway gates
    W = 4.80
    # 3 Heavy square brick piers (left, center-left walk gate, right driveway edge)
    pier_xs = (-W / 2 + 0.22, -0.55, W / 2 - 0.22)
    for px in pier_xs:
        m.add_box(px - 0.22, 0.0, -0.22, px + 0.22, 1.52, 0.22, "brick_nycha", uv_scale=0.58)
        m.add_box(px - 0.27, 1.52, -0.27, px + 0.27, 1.62, 0.27, "limestone")
        m.add_prism(px, 0.0, 1.62, 1.78, 0.26, 0.04, 4, "limestone", rot_offset=math.pi / 4)
    # Low brick wall span on left section + ornamental curved iron rails
    m.add_box(pier_xs[0] + 0.22, 0.0, -0.14, pier_xs[1] - 0.22, 0.62, 0.14, "brick_nycha", uv_scale=0.58)
    m.add_box(pier_xs[0] + 0.20, 0.62, -0.17, pier_xs[1] - 0.20, 0.69, 0.17, "limestone")

    def add_arched_gate_panel(x0: float, x1: float, y_base: float, y_edge: float, arch_rise: float, pickets: int) -> None:
        m.add_box(x0, y_base + 0.06, -0.02, x1, y_base + 0.10, 0.02, "wrought_iron")
        pts: List[Vec3] = []
        for i in range(pickets + 1):
            t = i / float(pickets)
            px = x0 + (x1 - x0) * t
            top_y = y_edge + arch_rise * math.sin(t * math.pi)
            pts.append((px, top_y, 0.0))
            if 0 < i < pickets:
                m.add_box(px - 0.01, y_base + 0.08, -0.01, px + 0.01, top_y, 0.01, "wrought_iron")
        m.add_tube(pts, 0.02, 0.02, 6, "wrought_iron")

    add_arched_gate_panel(pier_xs[0] + 0.22, pier_xs[1] - 0.22, 0.69, 1.22, 0.34, 9)
    # Wide double-leaf arched wrought-iron driveway gate on right span
    mid_x = (pier_xs[1] + pier_xs[2]) * 0.5
    add_arched_gate_panel(pier_xs[1] + 0.24, mid_x - 0.03, 0.08, 1.24, 0.42, 9)
    add_arched_gate_panel(mid_x + 0.03, pier_xs[2] - 0.24, 0.08, 1.24, 0.42, 9)
    return m


def build_modern_infill_balcony_bay() -> MeshBuilder:
    m = MeshBuilder("modern_infill_balcony_bay", ground_ao_height=0.0)
    # Contemporary Bed-Stuy / Harlem / Flushing 1-floor dark-cladding facade + cantilevered glass balcony (4.4m x 3.2m)
    W, H = 4.40, 3.20
    m.add_box(-W / 2, 0.0, -0.24, -1.65, H, 0.0, "modern_panel_dark")
    m.add_box(1.65, 0.0, -0.24, W / 2, H, 0.0, "modern_panel_dark")
    m.add_box(-1.65, 0.0, -0.24, 1.65, 0.22, 0.0, "modern_panel_dark")
    m.add_box(-1.65, 2.58, -0.24, 1.65, H, 0.0, "modern_panel_dark")
    # Floor-to-ceiling black aluminum slider doors & glass wall
    m.add_quad((-1.65, 0.22, -0.14), (1.65, 0.22, -0.14), (1.65, 2.58, -0.14), (-1.65, 2.58, -0.14), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_box(-1.65, 0.22, -0.24, 1.65, 2.58, -0.20, "concrete_dark", ao=0.55)
    for mx in (-1.62, -0.55, 0.55, 1.62):
        m.add_box(mx - 0.035, 0.22, -0.16, mx + 0.035, 2.58, -0.07, "window_frame")
    m.add_box(-1.65, 2.52, -0.16, 1.65, 2.58, -0.07, "window_frame")

    # Cantilevered concrete balcony slab + dark steel perimeter trim + tinted glass balustrade
    bw, bd = 3.50, 1.25
    m.add_box(-bw / 2, 0.0, 0.0, bw / 2, 0.20, bd, "concrete")
    m.add_box(-bw / 2 - 0.03, 0.0, bd - 0.05, bw / 2 + 0.03, 0.22, bd + 0.03, "modern_panel_dark")
    rh = 1.22
    m.add_box(-bw / 2, rh - 0.035, bd - 0.04, bw / 2, rh, bd + 0.01, "window_frame")
    m.add_box(-bw / 2, rh - 0.035, 0.0, -bw / 2 + 0.04, rh, bd, "window_frame")
    m.add_box(bw / 2 - 0.04, rh - 0.035, 0.0, bw / 2, rh, bd, "window_frame")
    for px in (-bw / 2 + 0.02, -0.60, 0.60, bw / 2 - 0.02):
        m.add_box(px - 0.02, 0.20, bd - 0.035, px + 0.02, rh, bd, "window_frame")
    m.add_quad((-bw / 2 + 0.04, 0.24, bd - 0.02), (bw / 2 - 0.04, 0.24, bd - 0.02), (bw / 2 - 0.04, rh - 0.04, bd - 0.02), (-bw / 2 + 0.04, rh - 0.04, bd - 0.02), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    return m


def build_beaux_arts_limestone_base() -> MeshBuilder:
    m = MeshBuilder("beaux_arts_limestone_base")
    # FiDi / Lower Manhattan grand limestone ground floor bay (4.8m wide x 5.4m tall) with tall arch & angled flagpole
    W, H = 4.80, 5.40
    # Heavy granite plinth + rusticated limestone pilasters flanking grand central arch
    m.add_box(-W / 2, 0.0, -0.45, -1.30, 0.72, 0.14, "concrete_dark")
    m.add_box(1.30, 0.0, -0.45, W / 2, 0.72, 0.14, "concrete_dark")
    m.add_box(-W / 2, 0.72, -0.45, -1.30, 4.65, 0.10, "limestone")
    m.add_box(1.30, 0.72, -0.45, W / 2, 4.65, 0.10, "limestone")
    # Decorative pilaster capitals & overhanging entablature cornice
    for sx in (-1.85, 1.85):
        m.add_box(sx - 0.45, 0.72, 0.10, sx + 0.45, 4.45, 0.22, "limestone")
        m.add_box(sx - 0.52, 4.45, 0.10, sx + 0.52, 4.65, 0.30, "limestone")
    m.add_box(-W / 2, 4.65, -0.45, W / 2, 5.15, 0.22, "limestone")
    m.add_box(-W / 2 - 0.05, 5.15, -0.45, W / 2 + 0.05, H, 0.42, "limestone")

    # Semicircular limestone arch spandrel + keystone over deeply recessed bronze-grid window
    arch_r, spring_y = 1.30, 3.20
    m.add_box(-1.30, 0.0, -0.45, 1.30, 0.55, -0.18, "concrete_dark")
    m.add_quad((-1.30, 0.55, -0.22), (1.30, 0.55, -0.22), (1.30, spring_y + arch_r, -0.22), (-1.30, spring_y + arch_r, -0.22), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.78)
    m.add_box(-1.30, 0.55, -0.45, 1.30, 4.65, -0.32, "concrete_dark", ao=0.50)
    # Bronze muntin window grid
    for mx in (-0.65, 0.0, 0.65):
        m.add_box(mx - 0.025, 0.55, -0.22, mx + 0.025, 4.50, -0.16, "dot_bronze_steel")
    for my in (1.50, 2.35, 3.20):
        m.add_box(-1.30, my - 0.03, -0.22, 1.30, my + 0.03, -0.15, "dot_bronze_steel")
    segs = 14
    for i in range(segs):
        a0, a1 = math.pi * (i / segs), math.pi * ((i + 1) / segs)
        x0, y0 = -arch_r * math.cos(a0), spring_y + arch_r * math.sin(a0)
        x1, y1 = -arch_r * math.cos(a1), spring_y + arch_r * math.sin(a1)
        m.add_quad((x0, y0, 0.10), (x1, y1, 0.10), (x1, 4.65, 0.10), (x0, 4.65, 0.10), "limestone")
        m.add_quad((x0, y0, -0.24), (x1, y1, -0.24), (x1, y1, 0.10), (x0, y0, 0.10), "limestone", ao=0.68)
    m.add_box(-0.18, 4.32, 0.10, 0.18, 4.74, 0.26, "limestone")  # carved central keystone

    # Iconic FiDi angled brass flagpole + draped flag mounted on right pilaster
    m.add_strut((1.85, 3.65, 0.22), (1.85, 5.10, 2.05), 0.025, 8, "aluminum")
    m.add_box(1.83, 4.10, 0.95, 1.87, 4.75, 1.90, "flag_red")
    m.add_box(1.825, 4.42, 1.42, 1.875, 4.76, 1.90, "flag_blue")
    return m


def build_industrial_loading_bay() -> MeshBuilder:
    m = MeshBuilder("industrial_loading_bay")
    # Queensbridge / DUMBO brick & concrete warehouse loading bay (5.0m wide x 4.4m tall)
    W, H = 5.00, 4.40
    m.add_box(-W / 2, 0.0, -0.40, -1.65, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(1.65, 0.0, -0.40, W / 2, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-1.65, 3.40, -0.40, 1.65, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2, H, -0.42, W / 2, H + 0.14, 0.06, "concrete")
    # Heavy concrete lintel + galvanized steel roll-up freight door
    m.add_box(-1.82, 3.35, -0.40, 1.82, 3.60, 0.08, "concrete")
    m.add_box(-1.65, 0.0, -0.26, 1.65, 3.35, -0.16, "corrugated_steel", uv_scale=0.80)
    # Protective yellow corner bollards & dark rubber dock bumpers
    for sx in (-1.85, 1.85):
        m.add_prism(sx, 0.28, 0.0, 1.05, 0.095, 0.095, 10, "safety_orange", smooth=True)
        m.add_box(sx - 0.08, 0.80, 0.0, sx + 0.08, 1.45, 0.14, "window_frame")
    # Industrial gooseneck wall floodlight above freight door
    m.add_box(-0.22, 3.72, 0.0, 0.22, 3.92, 0.28, "wrought_iron")
    m.add_box(-0.18, 3.69, 0.04, 0.18, 3.73, 0.24, "led_emissive")
    return m


def build_corner_gas_station_canopy() -> MeshBuilder:
    m = MeshBuilder("corner_gas_station_canopy")
    # Classic NYC corner gas station canopy (6.4m x 4.4m) + twin columns + dual fuel pump island
    W, D, clear_h = 6.40, 4.40, 4.35
    # Raised concrete pump island + stainless steel protective guard hoops
    m.add_box(-2.45, 0.0, -0.62, 2.45, 0.18, 0.62, "concrete")
    for sx in (-2.28, 2.28):
        m.add_strut((sx, 0.18, -0.42), (sx, 0.98, -0.42), 0.032, 8, "safety_orange")
        m.add_strut((sx, 0.18, 0.42), (sx, 0.98, 0.42), 0.032, 8, "safety_orange")
        m.add_strut((sx, 0.98, -0.42), (sx, 0.98, 0.42), 0.032, 8, "safety_orange")
    # Twin steel canopy support columns
    for cx in (-1.60, 1.60):
        m.add_box(cx - 0.18, 0.18, -0.18, cx + 0.18, clear_h, 0.18, "white_trim")
    # Two dual-sided fuel dispensers with screens & hose loops
    for px in (-0.65, 0.65):
        m.add_box(px - 0.36, 0.18, -0.26, px + 0.36, 1.15, 0.26, "aluminum")
        m.add_box(px - 0.34, 1.15, -0.22, px + 0.34, 1.92, 0.22, "window_frame")
        m.add_box(px - 0.26, 1.38, 0.22, px + 0.26, 1.66, 0.24, "kiosk_screen")
        m.add_box(px - 0.26, 1.38, -0.24, px + 0.26, 1.66, -0.22, "kiosk_screen")
        m.add_box(px - 0.38, 1.92, -0.26, px + 0.38, 2.15, 0.26, "gas_green")

    # Thick overhanging illuminated station canopy fascia (white deck + green brand stripe + bright soffit LEDs)
    m.add_box(-W / 2, clear_h, -D / 2, W / 2, clear_h + 0.92, D / 2, "white_trim")
    m.add_box(-W / 2 - 0.02, clear_h + 0.14, -D / 2 - 0.02, W / 2 + 0.02, clear_h + 0.56, D / 2 + 0.02, "gas_green")
    for lx in (-1.80, 0.0, 1.80):
        for lz in (-1.10, 1.10):
            m.add_box(lx - 0.32, clear_h - 0.03, lz - 0.32, lx + 0.32, clear_h + 0.01, lz + 0.32, "led_emissive")
    return m


def build_nyc_wood_utility_pole() -> MeshBuilder:
    m = MeshBuilder("nyc_wood_utility_pole")
    # Outer-borough NYC creosote timber utility pole (9.2m tall) with twin crossarms, transformer drum & cobra lamp
    m.add_prism(0.0, 0.0, 0.0, 9.20, 0.185, 0.125, 10, "creosote_wood", smooth=True, uv_scale=0.35)
    # Twin timber crossarms + steel diagonal braces + ceramic pin insulators
    for cy in (8.65, 7.85):
        m.add_box(-1.25, cy - 0.06, -0.20, 1.25, cy + 0.06, -0.08, "creosote_wood")
        m.add_strut((-0.65, cy - 0.04, -0.14), (0.0, cy - 0.55, -0.12), 0.016, 6, "galvanized_steel")
        m.add_strut((0.65, cy - 0.04, -0.14), (0.0, cy - 0.55, -0.12), 0.016, 6, "galvanized_steel")
        for ix in (-1.10, -0.55, 0.55, 1.10):
            m.add_prism(ix, -0.14, cy + 0.06, cy + 0.22, 0.045, 0.035, 8, "white_trim", smooth=True)
    # Cylindrical grey pole-mounted distribution transformer drum
    m.add_prism(0.0, 0.44, 6.45, 7.42, 0.26, 0.26, 14, "galvanized_steel", smooth=True)
    m.add_box(-0.08, 6.65, 0.12, 0.08, 7.25, 0.22, "wrought_iron")
    # Curved aluminum streetlamp arm extending +X
    arm = [(0.10 + 1.85 * (i / 10.0), 6.20 + 0.72 * math.sin((i / 10.0) * math.pi * 0.65), 0.0) for i in range(11)]
    m.add_tube(arm, 0.036, 0.026, 8, "aluminum")
    fx, fy = arm[-1][0], arm[-1][1]
    m.add_box(fx - 0.04, fy - 0.05, -0.11, fx + 0.50, fy + 0.05, 0.11, "aluminum")
    m.add_box(fx + 0.06, fy - 0.065, -0.08, fx + 0.44, fy - 0.045, 0.08, "led_emissive")
    return m


def build_nyc_silver_cobra_streetlight() -> MeshBuilder:
    m = MeshBuilder("nyc_silver_cobra_streetlight")
    # Standard NYC DOT galvanized silver aluminum tapered mast-arm streetlight (8.6m tall)
    m.add_box(-0.24, 0.0, -0.24, 0.24, 0.06, 0.24, "aluminum")
    m.add_prism(0.0, 0.0, 0.06, 0.55, 0.18, 0.15, 12, "aluminum", smooth=True)
    m.add_prism(0.0, 0.0, 0.55, 8.55, 0.135, 0.072, 12, "aluminum", smooth=True)
    # Curved tubular aluminum cobra-head davit arm extending +X to 2.85m
    arm = [(0.05 + 2.80 * (i / 14.0), 8.20 + 0.52 * math.sin((i / 14.0) * math.pi * 0.72), 0.0) for i in range(15)]
    m.add_tube(arm, 0.046, 0.032, 10, "aluminum")
    # Flat LED cobra-head fixture
    fx, fy = arm[-1][0], arm[-1][1]
    m.add_box(fx - 0.06, fy - 0.05, -0.13, fx + 0.58, fy + 0.05, 0.13, "aluminum")
    m.add_box(fx + 0.08, fy - 0.065, -0.09, fx + 0.50, fy - 0.048, 0.09, "led_emissive")
    return m


def build_nyc_highway_gantry_barrier() -> MeshBuilder:
    m = MeshBuilder("nyc_highway_gantry_barrier")
    # Expressway kit: Concrete Jersey barrier + W-beam guardrail + overhead green highway sign gantry (7.2m span)
    W = 7.20
    # Left continuous concrete Jersey median barrier (3.2m section)
    m.add_sloped_prism(-3.45, -2.85, -1.60, 1.60, 0.0, 0.0, 0.28, 0.28, "concrete")
    m.add_sloped_prism(-3.36, -2.94, -1.60, 1.60, 0.28, 0.28, 0.96, 0.96, "concrete")
    # Right galvanized W-beam highway guardrail on steel I-posts
    for gz in (-1.40, 0.0, 1.40):
        m.add_box(2.96, 0.0, gz - 0.05, 3.08, 0.78, gz + 0.05, "galvanized_steel")
    m.add_box(2.88, 0.42, -1.60, 2.96, 0.72, 1.60, "galvanized_steel")

    # Overhead galvanized steel truss highway sign gantry (clear height 5.4m)
    gh = 5.45
    for sx in (-W / 2 + 0.18, W / 2 - 0.18):
        m.add_prism(sx, 0.0, 0.0, 0.45, 0.34, 0.30, 8, "concrete")
        m.add_prism(sx, 0.0, 0.45, gh + 1.05, 0.18, 0.16, 10, "galvanized_steel", smooth=True)
    # Horizontal top & bottom gantry truss chords + diagonal web struts
    for ty in (gh, gh + 0.95):
        for tz in (-0.28, 0.28):
            m.add_strut((-W / 2 + 0.18, ty, tz), (W / 2 - 0.18, ty, tz), 0.055, 8, "galvanized_steel")
    for i in range(8):
        x0 = -W / 2 + 0.30 + i * ((W - 0.60) / 8.0)
        x1 = x0 + (W - 0.60) / 8.0
        m.add_strut((x0, gh, 0.28), (x1, gh + 0.95, 0.28), 0.032, 6, "galvanized_steel")
        m.add_strut((x0, gh, -0.28), (x1, gh + 0.95, -0.28), 0.032, 6, "galvanized_steel")
    # Twin green overhead interstate/bridge guide sign boards with white border bands
    for sx0, sx1 in ((-2.65, -0.15), (0.20, 2.65)):
        m.add_box(sx0, gh - 0.35, 0.30, sx1, gh + 1.25, 0.36, "highway_green")
        m.add_box(sx0 + 0.08, gh - 0.26, 0.355, sx1 - 0.08, gh - 0.20, 0.375, "white_trim")
        m.add_box(sx0 + 0.08, gh + 1.10, 0.355, sx1 - 0.08, gh + 1.16, 0.375, "white_trim")
        m.add_box(sx0 + 0.35, gh + 0.42, 0.355, sx1 - 0.35, gh + 0.62, 0.375, "white_trim")
    return m


def build_nyc_park_stone_retaining_wall() -> MeshBuilder:
    m = MeshBuilder("nyc_park_stone_retaining_wall")
    # Classic Sugar Hill / St. Nicholas Park / Staten Island fieldstone retaining wall + piers + black iron fence (4.2m)
    W = 4.20
    # Continuous battered fieldstone base wall + heavy limestone coping
    m.add_box(-W / 2, 0.0, -0.30, W / 2, 0.92, 0.30, "fieldstone", uv_scale=0.55)
    m.add_box(-W / 2, 0.92, -0.34, W / 2, 1.04, 0.34, "limestone")
    # Two chunky square stone park piers with overhanging limestone cap slabs
    for px in (-W / 2 + 0.36, W / 2 - 0.36):
        m.add_box(px - 0.36, 0.0, -0.38, px + 0.36, 1.68, 0.38, "fieldstone", uv_scale=0.55)
        m.add_box(px - 0.42, 1.68, -0.44, px + 0.42, 1.82, 0.44, "limestone")
    # Black iron park fence panel spanning between stone piers
    fx0, fx1 = -W / 2 + 0.72, W / 2 - 0.72
    for ry in (1.16, 1.72):
        m.add_box(fx0, ry - 0.02, -0.022, fx1, ry + 0.02, 0.022, "wrought_iron")
    for i in range(1, 16):
        x = fx0 + (fx1 - fx0) * (i / 16.0)
        m.add_box(x - 0.011, 1.04, -0.011, x + 0.011, 1.80, 0.011, "wrought_iron")
        m.add_prism(x, 0.0, 1.80, 1.88, 0.018, 0.002, 4, "wrought_iron", rot_offset=math.pi / 4)
    return m


def build_nyc_citibike_dock_station() -> MeshBuilder:
    m = MeshBuilder("nyc_citibike_dock_station")
    # Modular NYC Citi Bike rental rack (4.2m long: solar pay kiosk + 4 docks + 3 docked blue bikes)
    m.add_box(-2.10, 0.0, -0.32, 2.10, 0.06, 0.32, "concrete_dark")
    # Left vertical Citi Bike pay kiosk + solar panel hood + blue info screen
    m.add_box(-1.95, 0.06, -0.18, -1.42, 2.02, 0.18, "aluminum")
    m.add_box(-1.90, 0.92, 0.17, -1.47, 1.82, 0.21, "kiosk_screen")
    m.add_box(-2.00, 2.02, -0.24, -1.36, 2.12, 0.24, "citibike_blue")
    # 4 Metal docking triangles along the rail
    dock_xs = (-0.82, 0.05, 0.92, 1.78)
    for dx in dock_xs:
        m.add_box(dx - 0.08, 0.06, -0.24, dx + 0.08, 0.62, 0.18, "wrought_iron")
    # 3 Docked stylized blue Citi Bikes (wheels, step-through frame, handlebars, front basket)
    for bx in dock_xs[:3]:
        # Front & rear wheels (axis along X, bike points -Z into dock)
        for wz in (0.14, 1.18):
            m.add_tube(
                [(bx, 0.34 + 0.31 * math.sin(2 * math.pi * k / 14), wz + 0.31 * math.cos(2 * math.pi * k / 14)) for k in range(14)],
                0.024, 0.024, 6, "wrought_iron", closed=True
            )
        # Blue step-through frame, fork, seat post & handlebars
        m.add_strut((bx, 0.34, 0.14), (bx, 0.92, 0.28), 0.022, 6, "citibike_blue")
        m.add_strut((bx, 0.72, 0.25), (bx, 0.36, 0.72), 0.026, 6, "citibike_blue")
        m.add_strut((bx, 0.36, 0.72), (bx, 0.84, 0.88), 0.022, 6, "citibike_blue")
        m.add_strut((bx, 0.34, 1.18), (bx, 0.78, 0.86), 0.018, 6, "citibike_blue")
        m.add_strut((bx - 0.26, 0.94, 0.28), (bx + 0.26, 0.94, 0.28), 0.016, 6, "aluminum")
        m.add_box(bx - 0.18, 0.72, 0.04, bx + 0.18, 0.88, 0.26, "wrought_iron")  # front cargo basket
        m.add_box(bx - 0.08, 0.84, 0.78, bx + 0.08, 0.90, 0.98, "window_frame")  # saddle
    return m


def build_nyc_construction_street_pack() -> MeshBuilder:
    m = MeshBuilder("nyc_construction_street_pack")
    # Street clutter pack: LinkNYC Wi-Fi kiosk + orange construction barrel + plastic barrier + NYC STOP/25MPH pole
    # 1. LinkNYC Sidewalk Wi-Fi Kiosk (x = -1.65)
    m.add_box(-1.90, 0.0, -0.14, -1.40, 2.85, 0.14, "aluminum")
    m.add_box(-1.86, 0.65, 0.135, -1.44, 2.45, 0.16, "kiosk_screen")
    m.add_box(-1.86, 0.65, -0.16, -1.44, 2.45, -0.135, "kiosk_screen")
    # 2. Orange-and-White Striped Construction Barrel (x = -0.55)
    bx = -0.55
    m.add_prism(bx, 0.0, 0.0, 0.05, 0.34, 0.32, 12, "window_frame", smooth=True)
    m.add_prism(bx, 0.0, 0.05, 0.92, 0.23, 0.21, 14, "safety_orange", smooth=True)
    for sy0, sy1 in ((0.24, 0.38), (0.58, 0.72)):
        m.add_prism(bx, 0.0, sy0, sy1, 0.235, 0.228, 14, "white_trim", smooth=True, cap_top=False, cap_bottom=False)
    # 3. Water-Filled Orange Plastic Jersey Barrier (x = +0.55)
    m.add_sloped_prism(0.05, 1.45, -0.26, 0.26, 0.0, 0.0, 0.86, 0.86, "safety_orange")
    m.add_box(0.18, 0.56, 0.19, 1.32, 0.72, 0.23, "white_trim")
    # 4. NYC Regulatory Sign Pole ("ONE WAY" + Octagonal Red "STOP" Sign) (x = +1.95)
    px = 1.95
    m.add_prism(px, 0.0, 0.0, 2.95, 0.032, 0.032, 8, "galvanized_steel", smooth=True)
    # Octagonal red STOP sign facing +Z
    s_pts = [(px + 0.34 * math.cos(math.pi / 8 + k * math.pi / 4), 2.38 + 0.34 * math.sin(math.pi / 8 + k * math.pi / 4), 0.045) for k in range(8)]
    sc = (px, 2.38, 0.045)
    for k in range(8):
        m.add_tri(sc, s_pts[k], s_pts[(k + 1) % 8], "stop_red")
    m.add_box(px - 0.20, 2.32, 0.048, px + 0.20, 2.44, 0.055, "white_trim")
    # Black-and-white ONE WAY blade on top
    m.add_box(px - 0.42, 2.74, -0.02, px + 0.42, 2.96, 0.02, "window_frame")
    m.add_box(px - 0.34, 2.80, 0.022, px + 0.34, 2.90, 0.028, "white_trim")
    return m


WAVE2_BUILDERS = [
    ("detached_gable_house_front", "Detached Gable House Front", "Canarsie / Queens / Staten Island", build_detached_gable_house_front),
    ("canarsie_arched_brick_gate", "Canarsie Brick & Arch Gate", "Canarsie / East Flatbush Lots", build_canarsie_arched_brick_gate),
    ("modern_infill_balcony_bay", "Modern Glass Balcony Bay", "Bed-Stuy / Harlem / Flushing Infill", build_modern_infill_balcony_bay),
    ("beaux_arts_limestone_base", "Beaux-Arts Limestone Base", "FiDi / Lower Manhattan / Civic", build_beaux_arts_limestone_base),
    ("industrial_loading_bay", "Warehouse Loading Bay", "Queensbridge / DUMBO Industrial", build_industrial_loading_bay),
    ("corner_gas_station_canopy", "Corner Gas Station Canopy", "Avenue Corners / East Harlem", build_corner_gas_station_canopy),
    ("nyc_wood_utility_pole", "Wood Utility Pole & Xformer", "Canarsie / South Jamaica / SI", build_nyc_wood_utility_pole),
    ("nyc_silver_cobra_streetlight", "DOT Silver Cobra Streetlight", "Citywide Avenues & Expressways", build_nyc_silver_cobra_streetlight),
    ("nyc_highway_gantry_barrier", "Highway Gantry & Barriers", "Major Deegan / BQE / Bridge Ramps", build_nyc_highway_gantry_barrier),
    ("nyc_park_stone_retaining_wall", "Park Stone Retaining Wall", "Sugar Hill / St. George / Parks", build_nyc_park_stone_retaining_wall),
    ("nyc_citibike_dock_station", "Citi Bike Docking Station", "Manhattan / Brooklyn / Queens", build_nyc_citibike_dock_station),
    ("nyc_construction_street_pack", "Workzone, LinkNYC & Signs", "Citywide Sidewalk & Street Clutter", build_nyc_construction_street_pack),
]


def patch_viewer_dynamic(html: str, count: int) -> str:
    html = html.replace(
        "NYC Architectural Kit v3 — Real Scanned CC0 PBR + Outdoor Sky HDRI",
        f"Master {count}-Piece NYC Map Kit — Mapillary-Audited Photogrammetry PBR",
    )
    html = html.replace("All 12 Grid", f"All {count} Grid")
    html = html.replace(
        "const cols = 4, spacingX = 7.4, spacingZ = 7.8;",
        "const cols = 6, spacingX = 8.8, spacingZ = 9.2; const totalRows = Math.ceil(manifest.assets.length / cols);",
    )
    html = html.replace("const gz = (row - 1) * spacingZ;", "const gz = (row - (totalRows - 1) / 2) * spacingZ;")
    html = html.replace("camera.position.set(0, 14.5, 25.5);", "camera.position.set(0, 26.0, 44.0);")
    html = html.replace("const d = 28;", "const d = 52;")
    html = html.replace(
        "const hemi = new THREE.HemisphereLight(0xdbeafe, 0x3f3830, 0.45);\nscene.add(hemi);",
        "const hemi = new THREE.HemisphereLight(0xdbeafe, 0x5c5349, 0.85);\nscene.add(hemi);\n"
        "const bounceFill = new THREE.DirectionalLight(0xcbdcf5, 0.72);\nbounceFill.position.set(-20, 14, -14);\nscene.add(bounceFill);",
    )
    return html


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Mapillary-Audited Master NYC Photogrammetry PBR Kit")
    parser.add_argument("--out", default="assets/kit_of_parts", help="Output directory")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Shared CC0 PBR texture cache")
    parser.add_argument("--res", default="1k", choices=["1k", "2k"], help="Poly Haven texture resolution")
    parser.add_argument("--serve", action="store_true", help="Launch local HTTP server & open 3D QA viewer")
    parser.add_argument("--port", type=int, default=8945, help="Local preview server port")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    cache_dir = Path(args.tex_cache).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ph_tex, hdr_path = base_kit.ensure_polyhaven_assets(cache_dir, res=args.res)
    mat_catalog = build_wave2_materials(ph_tex, cache_dir)

    if hdr_path and hdr_path.exists():
        shutil.copy2(hdr_path, out_dir / "studio_sky.hdr")
    asph_dir = cache_dir / "asphalt_07"
    shutil.copy2(asph_dir / f"diff_{args.res}.jpg", out_dir / "asphalt_diff.jpg")
    shutil.copy2(asph_dir / f"nor_gl_{args.res}.jpg", out_dir / "asphalt_nor.jpg")
    shutil.copy2(asph_dir / f"arm_{args.res}.jpg", out_dir / "asphalt_arm.jpg")

    all_builders = list(base_kit.KIT_BUILDERS)
    if HAS_FULL_KIT:
        all_builders.extend(full_kit.NEW_KIT_BUILDERS)
    all_builders.extend(WAVE2_BUILDERS)

    manifest_assets = []
    print(f"Building Master {len(all_builders)}-Piece NYC PBR Kit -> {out_dir}\n")
    if not HAS_FULL_KIT:
        print("  [note] pipeline/scripts/build_nyc_kit_full.py not found -> building 24 modules (save it to auto-include all 36).\n")
    print(f"{'ASSET ID':<30} {'TRIS':>6}  {'SIZE (W x H x D m)':<20}  {'KB':>6}  USE CASE")
    print("-" * 98)

    for asset_id, label, usage, builder_fn in all_builders:
        mesh = builder_fn()
        glb_name = f"{asset_id}.glb"
        glb_path = out_dir / glb_name
        mesh.export_glb(glb_path, mat_catalog)
        bmin, bmax = mesh.bounds()
        dims = [round(bmax[0] - bmin[0], 2), round(bmax[1] - bmin[1], 2), round(bmax[2] - bmin[2], 2)]
        tris = mesh.tri_count()
        kb = glb_path.stat().st_size / 1024.0
        print(f"{asset_id:<30} {tris:>6}  {dims[0]:.2f} x {dims[1]:.2f} x {dims[2]:.2f}      {kb:>5.0f}K  {usage}")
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
        "schema_version": 5,
        "coordinate_system": "glTF_Y_UP_METERS",
        "pbr_source": "PolyHaven_CC0_Photogrammetry",
        "mapillary_audited": True,
        "asset_count": len(manifest_assets),
        "assets": manifest_assets,
    }
    (out_dir / "kit_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "inspect_kit.html").write_text(patch_viewer_dynamic(base_kit.INSPECT_HTML, len(manifest_assets)), encoding="utf-8")

    total_tris = sum(a["triangles"] for a in manifest_assets)
    print("-" * 98)
    print(f"Done: {len(manifest_assets)} Photogrammetry PBR .glb modules ({total_tris:,} total tris)\n")

    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
        url = f"http://127.0.0.1:{args.port}/inspect_kit.html"
        print(f"Opening Master NYC Kit QA studio at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped local preview server.")


if __name__ == "__main__":
    main()