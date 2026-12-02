"""Layer 2 procedural Clean-IP PBR material library.

Generates seamless, tileable ``size x size`` PBR maps (albedo, OpenGL
tangent-space normal, ORM = occlusion/roughness/metallic) for every material in
``glb_exporter.MATERIAL_ORDER`` plus ``LANDSCAPE_MATERIAL_ORDER`` using only
NumPy + Pillow. Every pixel is synthesised from code, so the output is 100%
commercially owned.

One texture tile covers ``UV_TILE_METRES`` (4 m) of world space, matching the
UV scaling of the glb exporter. Regional palettes vary the colour tones so each
city profile can pick a distinct facade look.
"""
from __future__ import annotations

import hashlib
import json
import os
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .glb_exporter import (
    INTERIOR_MATERIAL_ORDER,
    LANDSCAPE_MATERIAL_ORDER,
    MATERIAL_ORDER,
    SURFACE_MATERIAL_ORDER,
)

DEFAULT_PALETTE = "northeast_brick_limestone_glass"
DEFAULT_OUT_ROOT = Path(
    r"D:\nyc-map-build\master_ir\textures" if os.name == "nt" else "/tmp/nyc-map-build/master_ir/textures"
)
ENHANCED_SPECULAR_MATERIALS: tuple[str, ...] = ("Ground_Asphalt", "Ground_Concrete")

# Colours are sRGB 0-255 triples.
PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "northeast_brick_limestone_glass": {
        "brick": (132, 62, 48),
        "mortar": (152, 145, 136),
        "stone": (182, 176, 164),
        "glass": (64, 92, 108),
        "spandrel": (38, 46, 52),
        "mullion": (138, 144, 148),
        "tar": (46, 48, 50),
        "asphalt": (40, 41, 44),
        "grass": (68, 104, 52),
        "sidewalk": (166, 164, 158),
        "parking": (31, 33, 36),
        "stripe": (228, 228, 222),
        "iron": (34, 37, 40),
        "water": (32, 104, 143),
        "green_roof": (74, 118, 62),
        "shingle": (108, 86, 74),
    },
    "sunbelt_stucco_deco": {
        "brick": (214, 170, 128),
        "mortar": (224, 212, 190),
        "stone": (232, 218, 190),
        "glass": (96, 156, 160),
        "spandrel": (70, 98, 96),
        "mullion": (196, 188, 170),
        "tar": (92, 84, 78),
        "asphalt": (56, 54, 54),
        "grass": (86, 122, 58),
        "sidewalk": (204, 196, 182),
        "parking": (44, 43, 45),
        "stripe": (236, 228, 200),
        "iron": (48, 52, 54),
        "water": (48, 126, 151),
        "green_roof": (92, 134, 68),
        "shingle": (166, 104, 76),
    },
    "midwest_masonry": {
        "brick": (118, 72, 54),
        "mortar": (146, 142, 134),
        "stone": (150, 148, 140),
        "glass": (82, 104, 102),
        "spandrel": (46, 50, 48),
        "mullion": (112, 118, 118),
        "tar": (40, 42, 42),
        "asphalt": (36, 36, 38),
        "grass": (64, 98, 50),
        "sidewalk": (156, 154, 148),
        "parking": (30, 31, 33),
        "stripe": (224, 224, 216),
        "iron": (32, 34, 36),
        "water": (38, 92, 126),
        "green_roof": (68, 106, 58),
        "shingle": (92, 82, 78),
    },
}


# --------------------------------------------------------------------------- helpers
def _rng(palette: str, material: str) -> np.random.Generator:
    return np.random.default_rng(zlib.crc32(f"{palette}/{material}".encode()))


def _pnoise(rng: np.random.Generator, size: int, cells: int) -> np.ndarray:
    """Periodic value noise in [0, 1] (wraps exactly at the tile borders)."""
    g = rng.random((cells, cells))
    t = np.arange(size) * cells / size
    i0 = np.floor(t).astype(int)
    f = t - i0
    s = f * f * (3.0 - 2.0 * f)
    i1 = (i0 + 1) % cells
    a, b = g[np.ix_(i0, i0)], g[np.ix_(i0, i1)]
    c, d = g[np.ix_(i1, i0)], g[np.ix_(i1, i1)]
    sx, sy = s[None, :], s[:, None]
    return (a * (1 - sx) + b * sx) * (1 - sy) + (c * (1 - sx) + d * sx) * sy


def _fbm(rng: np.random.Generator, size: int, base: int = 4, octaves: int = 5) -> np.ndarray:
    total = np.zeros((size, size))
    amp, norm = 1.0, 0.0
    for o in range(octaves):
        total += amp * _pnoise(rng, size, base * (2 ** o))
        norm += amp
        amp *= 0.5
    return total / norm


def _rgb(c: tuple[int, int, int]) -> np.ndarray:
    return np.array(c, dtype=np.float64) / 255.0


def _normal_from_height(h: np.ndarray, strength: float) -> np.ndarray:
    """OpenGL (+Y up) tangent-space normal map from a height field, wrap-around."""
    dx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5
    d_row = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 0.5
    nx, ny, nz = -dx * strength, d_row * strength, np.ones_like(h)
    inv = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    n = np.stack([nx * inv, ny * inv, nz * inv], axis=-1)
    return n * 0.5 + 0.5


def _to_u8(a: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(a * 255.0), 0, 255).astype(np.uint8)


def _pack(albedo: np.ndarray, height: np.ndarray, ao: np.ndarray, rough: np.ndarray,
          metal: np.ndarray, strength: float) -> dict[str, np.ndarray]:
    return {
        "albedo": _to_u8(albedo),
        "normal": _to_u8(_normal_from_height(height, strength)),
        "orm": _to_u8(np.stack([ao, rough, metal], axis=-1)),
    }


def _grid(size: int) -> tuple[np.ndarray, np.ndarray]:
    """(y, x) pixel index grids scaled to a 512-px reference so layouts scale with size."""
    ref = np.arange(size) * (512.0 / size)
    return ref[:, None] * np.ones((1, size)), np.ones((size, 1)) * ref[None, :]


def _window_masks(y: np.ndarray, x: np.ndarray, cols: int = 2) -> dict[str, Any]:
    """Authentic NYC double-hung recessed window layout inside one 4 m tile (512-px space)."""
    cell = 512.0 / cols
    xc = np.mod(x, cell)
    opening = (xc >= 78) & (xc < cell - 78) & (y >= 132) & (y < 356)
    sash_bar = opening & (((y >= 240) & (y < 248)) | ((xc >= cell * 0.5 - 3) & (xc < cell * 0.5 + 3)))
    glass = opening & ~sash_bar
    frame = ((xc >= 70) & (xc < cell - 70) & (y >= 124) & (y < 362) & ~opening) | sash_bar
    sill = (xc >= 62) & (xc < cell - 62) & (y >= 362) & (y < 378)
    lintel = (xc >= 64) & (xc < cell - 64) & (y >= 110) & (y < 124)
    shade_band = opening & (y < 192) & ((np.floor(x / cell).astype(int) % 2) == 1)
    return {
        "glass": glass,
        "frame": frame,
        "sill": sill,
        "lintel": lintel,
        "shade": shade_band,
    }


# --------------------------------------------------------------------------- materials
def _mat_brick(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Weathered NYC red-brown running-bond brick with dark recessed double-hung windows."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 8, 512) / 16).astype(int) % 32
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 8 + off, 512)
    ym = np.mod(y + 8, 16)
    xm = np.mod(xs, 64)
    mortar = (ym < 2) | (xm < 2)
    tint = rng.random((32, 8))
    bi = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, bi]
    grain = _fbm(rng, size, 16, 4)
    weather = _fbm(rng, size, 4, 3)

    brick = (
        _rgb(p["brick"])[None, None, :]
        * (0.76 + 0.32 * t[..., None])
        * (0.86 + 0.24 * grain[..., None])
        * (0.88 + 0.20 * weather[..., None])
    )
    mortar_col = _rgb(p["mortar"])[None, None, :] * (0.72 + 0.24 * grain[..., None])
    albedo = np.where(mortar[..., None], mortar_col, brick)
    height = np.where(mortar, 0.15, 0.72 + 0.18 * grain)
    ao = np.where(mortar, 0.62, 0.96)
    rough = np.where(mortar, 0.95, 0.86)
    metal = np.zeros((size, size))

    w = _window_masks(y, x, cols=2)
    stone = _rgb(p["stone"])[None, None, :] * (0.84 + 0.18 * grain[..., None])
    dark_frame = np.array([0.14, 0.15, 0.16])[None, None, :]
    dark_glass = _rgb(p["spandrel"])[None, None, :] * 0.42 * (0.82 + 0.35 * weather[..., None])
    blind_col = np.array([0.30, 0.29, 0.27])[None, None, :] * (0.85 + 0.25 * grain[..., None])
    pane = np.where(w["shade"][..., None], blind_col, dark_glass)

    for mask, col, hgt, rgh, m_val in (
        (w["lintel"], stone * 0.92, 0.86, 0.82, 0.0),
        (w["sill"], stone, 0.94, 0.80, 0.0),
        (w["frame"], dark_frame, 0.38, 0.48, 0.35),
    ):
        albedo = np.where(mask[..., None], col, albedo)
        height = np.where(mask, hgt, height)
        ao = np.where(mask, 0.82, ao)
        rough = np.where(mask, rgh, rough)
        metal = np.where(mask, m_val, metal)

    albedo = np.where(w["glass"][..., None], pane, albedo)
    height = np.where(w["glass"], 0.08, height)
    ao = np.where(w["glass"], 0.55, ao)
    rough = np.where(w["glass"], 0.12, rough)
    metal = np.where(w["glass"], 0.18, metal)
    return _pack(albedo, height, ao, rough, metal, 4.5)


def _mat_glass(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    y, x = _grid(size)
    mull = np.mod(x + 64, 128) < 8
    spandrel = (y >= 300) & (y < 372)
    transom = ((y >= 292) & (y < 300)) | ((y >= 372) & (y < 380))
    sheen = _fbm(rng, size, 2, 3)
    grad = 0.75 + 0.35 * sheen
    glass = _rgb(p["glass"])[None, None, :] * grad[..., None]
    span = _rgb(p["spandrel"])[None, None, :] * (0.9 + 0.2 * sheen[..., None])
    frame = _rgb(p["mullion"])[None, None, :]
    frame_mask = mull | transom
    albedo = np.where(spandrel[..., None], span, glass)
    albedo = np.where(frame_mask[..., None], frame, albedo)
    height = np.where(frame_mask, 0.8, np.where(spandrel, 0.45, 0.3))
    ao = np.where(frame_mask, 1.0, 0.85)
    rough = np.where(frame_mask, 0.35, np.where(spandrel, 0.45, 0.08))
    metal = np.where(frame_mask, 0.85, np.where(spandrel, 0.2, 0.1))
    return _pack(albedo, height, ao, rough, metal, 3.0)


def _mat_concrete(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    y, x = _grid(size)
    row = np.floor(np.mod(y + 29, 512) / 64).astype(int) % 8
    off = np.where(row % 2 == 1, 64, 0)
    xs = np.mod(x + 37 + off, 512)
    joint = (np.mod(y + 29, 64) < 2) | (np.mod(xs, 128) < 2)
    tint = rng.random((8, 4))
    t = tint[row, (np.floor(xs / 128).astype(int)) % 4]
    grain = _fbm(rng, size, 8, 5)
    speck = _pnoise(rng, size, 128)
    block = _rgb(p["stone"])[None, None, :] * (0.88 + 0.16 * t[..., None]) * (0.9 + 0.2 * grain[..., None])
    block = block * (0.96 + 0.08 * speck[..., None])
    albedo = np.where(joint[..., None], block * 0.62, block)
    height = np.where(joint, 0.0, 0.6 + 0.25 * grain)
    ao = np.where(joint, 0.5, 1.0)
    rough = np.where(joint, 0.95, 0.88)

    w = _window_masks(y, x)
    recess = w["frame"] | w["glass"]
    albedo = np.where(w["frame"][..., None], block * 0.42, albedo)
    pane = _rgb(p["glass"])[None, None, :] * 0.42 * (0.8 + 0.4 * grain[..., None])
    albedo = np.where(w["glass"][..., None], pane, albedo)
    height = np.where(w["frame"], 0.15, height)
    height = np.where(w["glass"], 0.10, height)
    height = np.where(w["sill"], 0.9, height)
    albedo = np.where(w["sill"][..., None], block * 1.04, albedo)
    ao = np.where(recess, 0.55, ao)
    rough = np.where(w["glass"], 0.12, rough)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 4.0)


def _mat_tar(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    y, x = _grid(size)
    gravel = _pnoise(rng, size, 256)
    mid = _fbm(rng, size, 8, 4)
    seam = (np.mod(x + 70, 128) < 3)
    patch = (np.mod(y + 200, 256) < 2) & ~seam
    base = _rgb(p["tar"])[None, None, :]
    albedo = base * (0.7 + 0.5 * gravel[..., None]) * (0.9 + 0.2 * mid[..., None])
    albedo = np.where((seam | patch)[..., None], albedo * 0.7, albedo)
    height = 0.5 * gravel + 0.3 * mid - np.where(seam | patch, 0.25, 0.0)
    ao = np.where(seam | patch, 0.7, 0.85 + 0.15 * gravel)
    rough = 0.88 + 0.08 * gravel
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.5)


def _mat_asphalt(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless weathered NYC asphalt without repeating crosswalk stripes."""
    grain = _pnoise(rng, size, 256)
    mid = _fbm(rng, size, 6, 5)
    macro = _fbm(rng, size, 2, 3)
    agg = (_pnoise(rng, size, 192) > 0.88).astype(np.float64)
    base = _rgb(p["asphalt"])[None, None, :]
    albedo = (
        base
        * (0.82 + 0.32 * grain[..., None])
        * (0.86 + 0.28 * mid[..., None])
        * (0.90 + 0.20 * macro[..., None])
    )
    albedo = albedo + agg[..., None] * 0.06
    tar_patch = (_fbm(rng, size, 8, 4) > 0.72).astype(np.float64)
    albedo = albedo * (1.0 - 0.14 * tar_patch[..., None])
    height = 0.55 * grain + 0.30 * mid + 0.12 * agg - 0.08 * tar_patch
    ao = 0.86 + 0.14 * grain
    rough = np.clip(0.89 - 0.10 * agg - 0.12 * tar_patch, 0.45, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 2.8)


def _mat_grass(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Lush NYC park and housing-courtyard lawn turf."""
    blade = _pnoise(rng, size, 256)
    clump = _fbm(rng, size, 8, 5)
    patch = _fbm(rng, size, 2, 3)
    base = _rgb(p.get("grass", (68, 104, 52)))[None, None, :]
    dry_tint = np.array([0.42, 0.40, 0.22])[None, None, :]
    lush = base * (0.75 + 0.45 * blade[..., None]) * (0.82 + 0.36 * clump[..., None])
    mix = np.clip((patch - 0.58) * 2.2, 0.0, 0.45)[..., None]
    albedo = lush * (1.0 - mix) + dry_tint * mix
    height = 0.60 * blade + 0.40 * clump
    ao = 0.72 + 0.28 * blade
    rough = np.clip(0.86 + 0.10 * (1.0 - blade), 0.70, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.2)


def _mat_sidewalk_concrete(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """NYC brushed concrete sidewalk & courtyard flagstones (subtle realistic control joints)."""
    y, x = _grid(size)
    joint_x = (np.mod(x + 64, 256) < 2)
    joint_y = (np.mod(y + 64, 256) < 2)
    joint = joint_x | joint_y
    grain = _pnoise(rng, size, 256)
    wear = _fbm(rng, size, 4, 4)
    base = _rgb(p.get("sidewalk", (166, 164, 158)))[None, None, :]
    slab_id = (
        np.floor(np.mod(y + 64, 512) / 256).astype(int) * 2
        + np.floor(np.mod(x + 64, 512) / 256).astype(int)
    ) % 4
    slab_tint = np.array([0.985, 1.01, 1.00, 0.975])[slab_id][..., None]
    albedo = base * slab_tint * (0.92 + 0.14 * grain[..., None]) * (0.92 + 0.14 * wear[..., None])
    albedo = np.where(joint[..., None], albedo * 0.84, albedo)
    height = np.where(joint, 0.25, 0.65 + 0.22 * grain + 0.10 * wear)
    ao = np.where(joint, 0.78, 0.94 + 0.06 * grain)
    rough = np.where(joint, 0.94, 0.84 + 0.08 * wear)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 2.0)


def _mat_parking_lot(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Clean weathered dark sealed NYC parking-lot asphalt (ZERO baked stall lines; 3D OBB stalls emitted in geometry)."""
    grain = _pnoise(rng, size, 256)
    mid = _fbm(rng, size, 6, 4)
    macro = _fbm(rng, size, 3, 3)
    base = _rgb(p.get("parking", (34, 36, 39)))[None, None, :]
    oil_patch = (_fbm(rng, size, 5, 4) > 0.70).astype(np.float64)

    albedo = (
        base
        * (0.86 + 0.26 * grain[..., None])
        * (0.88 + 0.24 * mid[..., None])
        * (0.92 + 0.16 * macro[..., None])
    )
    albedo = albedo * (1.0 - 0.14 * oil_patch[..., None])
    height = 0.54 * grain + 0.30 * mid + 0.16 * macro - 0.06 * oil_patch
    ao = 0.86 + 0.14 * grain
    rough = np.clip(0.88 - 0.12 * oil_patch + 0.08 * mid, 0.48, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 2.2)


def _mat_fence_metal(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Painted NYC black/charcoal wrought-iron & steel court framing."""
    y, x = _grid(size)
    grain = _fbm(rng, size, 16, 4)
    picket = np.mod(x + 16, 64) < 8
    rail = (np.mod(y + 24, 256) < 12)
    bar = picket | rail
    base = _rgb(p.get("iron", (34, 37, 40)))[None, None, :]
    albedo = base * (0.85 + 0.30 * grain[..., None])
    albedo = np.where(bar[..., None], albedo * 1.12, albedo * 0.78)
    height = np.where(bar, 0.82 + 0.12 * grain, 0.35 + 0.10 * grain)
    ao = np.where(bar, 0.95, 0.72)
    rough = np.where(bar, 0.38 + 0.12 * grain, 0.52)
    metal = np.where(bar, 0.82, 0.60)
    return _pack(albedo, height, ao, rough, metal, 2.6)


def _mat_water(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Silky, non-tiling multi-scale river/harbour water surface (zero grid/diamond repetition)."""
    macro = _fbm(rng, size, 3, 5)
    mid_chop = _fbm(rng, size, 7, 5)
    fine_rip = _fbm(rng, size, 19, 4)
    swell = 0.50 * macro + 0.35 * mid_chop + 0.15 * fine_rip
    sheen = np.clip(0.88 + 0.16 * swell + 0.06 * fine_rip, 0.78, 1.12)
    base = _rgb(p["water"])[None, None, :]
    trough_tint = np.array([0.90, 0.95, 1.00])[None, None, :]
    crest_tint = np.array([1.04, 1.06, 1.04])[None, None, :]
    tint = trough_tint * (1.0 - swell[..., None]) + crest_tint * swell[..., None]
    albedo = np.clip(base * tint * sheen[..., None], 0.0, 1.0)
    height = 0.45 * macro + 0.35 * mid_chop + 0.20 * fine_rip
    ao = np.clip(0.92 + 0.08 * swell, 0.84, 1.0)
    rough = np.clip(0.08 + 0.10 * mid_chop + 0.06 * fine_rip, 0.06, 0.28)
    metal = np.zeros((size, size))
    return _pack(albedo, height, ao, rough, metal, 0.9)


def _mat_green_roof(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless NYC extensive sedum/green-roof tray mat with gravel drainage seams."""
    y, x = _grid(size)
    sedum = _pnoise(rng, size, 192)
    clump = _fbm(rng, size, 8, 5)
    tray_seam = (np.mod(x + 64, 256) < 4) | (np.mod(y + 64, 256) < 4)
    base = _rgb(p.get("green_roof", (74, 118, 62)))[None, None, :]
    soil = np.array([0.28, 0.25, 0.21])[None, None, :]
    foliage = base * (0.76 + 0.42 * sedum[..., None]) * (0.84 + 0.32 * clump[..., None])
    albedo = np.where(tray_seam[..., None], soil * (0.85 + 0.30 * sedum[..., None]), foliage)
    height = np.where(tray_seam, 0.20 + 0.15 * sedum, 0.55 * sedum + 0.45 * clump)
    ao = np.where(tray_seam, 0.68, 0.78 + 0.22 * sedum)
    rough = np.clip(0.84 + 0.12 * (1.0 - sedum), 0.68, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.0)


def _mat_shingle_roof(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless architectural asphalt-shingle roofing for detached outer-borough homes."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 16, 512) / 32).astype(int) % 16
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 16 + off, 512)
    ym = np.mod(y + 16, 32)
    xm = np.mod(xs, 64)
    lap_shadow = ym < 3
    tab_gap = xm < 2
    seam = lap_shadow | tab_gap
    tint = rng.random((16, 8))
    ti = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, ti]
    granule = _pnoise(rng, size, 256)
    weather = _fbm(rng, size, 4, 4)
    base = _rgb(p.get("shingle", (108, 86, 74)))[None, None, :]
    tab = (
        base
        * (0.80 + 0.30 * t[..., None])
        * (0.84 + 0.28 * granule[..., None])
        * (0.90 + 0.20 * weather[..., None])
    )
    albedo = np.where(seam[..., None], tab * 0.58, tab)
    height = np.where(seam, 0.15, 0.50 + 0.30 * (ym / 32.0) + 0.20 * granule)
    ao = np.where(seam, 0.58, 0.88 + 0.12 * granule)
    rough = np.clip(0.88 + 0.09 * granule, 0.72, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.2)


def _mat_brown_brick_plain(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Warm brown/terracotta ribbed masonry (#8A614A) with subtle vertical flutes & ZERO painted windows."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 8, 512) / 16).astype(int) % 32
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 8 + off, 512)
    ym = np.mod(y + 8, 16)
    xm = np.mod(xs, 64)
    mortar = (ym < 2) | (xm < 2)
    # Subtle ribbed architectural block fluting characteristic of Bronx waterfront towers
    rib = (np.mod(x + 4, 16) < 3) & ~mortar
    tint = rng.random((32, 8))
    bi = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, bi]
    grain = _fbm(rng, size, 16, 4)
    weather = _fbm(rng, size, 4, 3)

    base_brown = np.array([138.0, 97.0, 74.0]) / 255.0  # #8A614A
    mortar_base = np.array([150.0, 141.0, 131.0]) / 255.0
    brick = (
        base_brown[None, None, :]
        * (0.82 + 0.28 * t[..., None])
        * (0.88 + 0.22 * grain[..., None])
        * (0.90 + 0.18 * weather[..., None])
    )
    brick = np.where(rib[..., None], brick * 0.90, brick)
    mortar_col = mortar_base[None, None, :] * (0.78 + 0.20 * grain[..., None])
    albedo = np.where(mortar[..., None], mortar_col, brick)
    height = np.where(mortar, 0.14, np.where(rib, 0.56 + 0.14 * grain, 0.78 + 0.16 * grain))
    ao = np.where(mortar, 0.62, np.where(rib, 0.84, 0.96))
    rough = np.where(mortar, 0.95, 0.86 + 0.06 * (1.0 - grain))
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 4.0)


def _mat_tan_brick_plain(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Buff/tan pre-war & public-housing running-bond brick + mortar with ZERO painted windows."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 8, 512) / 16).astype(int) % 32
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 8 + off, 512)
    ym = np.mod(y + 8, 16)
    xm = np.mod(xs, 64)
    mortar = (ym < 2) | (xm < 2)
    tint = rng.random((32, 8))
    bi = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, bi]
    grain = _fbm(rng, size, 16, 4)
    weather = _fbm(rng, size, 4, 3)

    base_tan = np.array([196.0, 171.0, 134.0]) / 255.0
    mortar_base = np.array([168.0, 162.0, 150.0]) / 255.0
    brick = (
        base_tan[None, None, :]
        * (0.84 + 0.26 * t[..., None])
        * (0.88 + 0.22 * grain[..., None])
        * (0.90 + 0.18 * weather[..., None])
    )
    mortar_col = mortar_base[None, None, :] * (0.76 + 0.22 * grain[..., None])
    albedo = np.where(mortar[..., None], mortar_col, brick)
    height = np.where(mortar, 0.14, 0.74 + 0.18 * grain)
    ao = np.where(mortar, 0.64, 0.96)
    rough = np.where(mortar, 0.95, 0.85 + 0.07 * (1.0 - grain))
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 4.0)


def _mat_brick_plain(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Weathered Bronx running-bond red/brown brick + mortar with ZERO painted windows."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 8, 512) / 16).astype(int) % 32
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 8 + off, 512)
    ym = np.mod(y + 8, 16)
    xm = np.mod(xs, 64)
    mortar = (ym < 2) | (xm < 2)
    tint = rng.random((32, 8))
    bi = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, bi]
    grain = _fbm(rng, size, 16, 4)
    weather = _fbm(rng, size, 4, 3)

    brick = (
        _rgb(p["brick"])[None, None, :]
        * (0.76 + 0.34 * t[..., None])
        * (0.86 + 0.24 * grain[..., None])
        * (0.88 + 0.20 * weather[..., None])
    )
    mortar_col = _rgb(p["mortar"])[None, None, :] * (0.74 + 0.22 * grain[..., None])
    albedo = np.where(mortar[..., None], mortar_col, brick)
    height = np.where(mortar, 0.14, 0.74 + 0.18 * grain)
    ao = np.where(mortar, 0.62, 0.96)
    rough = np.where(mortar, 0.95, 0.86 + 0.06 * (1.0 - grain))
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 4.2)


def _mat_concrete_plain(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Precast architectural concrete panels + crisp seams with ZERO painted windows."""
    y, x = _grid(size)
    row = np.floor(np.mod(y + 29, 512) / 64).astype(int) % 8
    off = np.where(row % 2 == 1, 64, 0)
    xs = np.mod(x + 37 + off, 512)
    joint = (np.mod(y + 29, 64) < 2) | (np.mod(xs, 128) < 2)
    # Subtle architectural form-tie recesses centered inside each panel
    py = np.mod(y + 29, 64)
    px = np.mod(xs, 128)
    tie = (((px >= 24) & (px < 27)) | ((px >= 100) & (px < 103))) & ((py >= 30) & (py < 33))
    tint = rng.random((8, 4))
    t = tint[row, (np.floor(xs / 128).astype(int)) % 4]
    grain = _fbm(rng, size, 8, 5)
    speck = _pnoise(rng, size, 128)
    # Warm tan-limestone precast concrete tone matching Bronx waterfront towers
    base_col = _rgb(p["stone"]) * np.array([1.01, 0.99, 0.95])
    block = base_col[None, None, :] * (0.90 + 0.13 * t[..., None]) * (0.90 + 0.18 * grain[..., None])
    block = block * (0.96 + 0.08 * speck[..., None])
    albedo = np.where((joint | tie)[..., None], block * 0.64, block)
    height = np.where(joint, 0.06, np.where(tie, 0.25, 0.64 + 0.22 * grain))
    ao = np.where(joint, 0.56, np.where(tie, 0.72, 0.94 + 0.06 * grain))
    rough = np.where(joint, 0.95, 0.86 + 0.06 * (1.0 - speck))
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.4)


def _mat_interior_plaster(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Warm off-white / soft-grey painted NYC apartment and corridor plaster."""
    stipple = _pnoise(rng, size, 256)
    roller = _fbm(rng, size, 12, 4)
    macro = _fbm(rng, size, 2, 3)
    base = np.array([224.0, 220.0, 212.0]) / 255.0
    albedo = (
        base[None, None, :]
        * (0.95 + 0.07 * stipple[..., None])
        * (0.96 + 0.06 * roller[..., None])
        * (0.97 + 0.05 * macro[..., None])
    )
    height = 0.45 * stipple + 0.35 * roller + 0.20 * macro
    ao = 0.92 + 0.08 * roller
    rough = np.clip(0.84 + 0.08 * (1.0 - stipple), 0.72, 0.96)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 0.9)


def _mat_interior_tile(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Public-housing lobby glazed ceramic wall & floor tile with subtle grout lines."""
    y, x = _grid(size)
    cell = 64.0  # 8x8 tiles per 4 m UV repeat (0.5 m lobby architectural ceramic modules)
    # Offset by half a cell (32 px) so tile border seams sit safely inside the texture, not on pixel 0/N-1
    xs = np.mod(x + 32.0, 512.0)
    ys = np.mod(y + 32.0, 512.0)
    gx = np.mod(xs, cell)
    gy = np.mod(ys, cell)
    grout = (gx < 2.5) | (gy < 2.5)
    bevel = ((gx < 5.0) | (gx > cell - 2.5) | (gy < 5.0) | (gy > cell - 2.5)) & ~grout
    tx = (np.floor(xs / cell).astype(int)) % 8
    ty = (np.floor(ys / cell).astype(int)) % 8
    tile_tint = rng.random((8, 8))
    t = tile_tint[ty, tx]
    glaze = _fbm(rng, size, 8, 4)
    speck = _pnoise(rng, size, 192)

    base = np.array([202.0, 197.0, 186.0]) / 255.0
    grout_col = np.array([138.0, 134.0, 128.0]) / 255.0
    tile_col = base[None, None, :] * (0.93 + 0.11 * t[..., None]) * (0.95 + 0.08 * glaze[..., None])
    tile_col = tile_col * (0.98 + 0.04 * speck[..., None])
    albedo = np.where(grout[..., None], grout_col[None, None, :] * (0.90 + 0.16 * speck[..., None]), tile_col)
    height = np.where(grout, 0.15, np.where(bevel, 0.62, 0.85 + 0.06 * glaze))
    ao = np.where(grout, 0.66, 0.95 + 0.05 * glaze)
    rough = np.where(grout, 0.90, np.clip(0.26 + 0.09 * (1.0 - glaze), 0.18, 0.42))
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 2.2)


def _mat_interior_ceiling(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Matte acoustic / painted concrete interior ceiling slab with ZERO windows."""
    fine = _pnoise(rng, size, 256)
    mid = _fbm(rng, size, 8, 4)
    base = np.array([232.0, 231.0, 227.0]) / 255.0
    albedo = base[None, None, :] * (0.95 + 0.07 * fine[..., None]) * (0.97 + 0.05 * mid[..., None])
    height = 0.60 * fine + 0.40 * mid
    ao = 0.93 + 0.07 * mid
    rough = np.clip(0.91 + 0.06 * (1.0 - fine), 0.84, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 0.8)


def _mat_playground_epdm(base_rgb: tuple[float, float, float], rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless poured-in-place EPDM rubber playground safety surfacing."""
    fine = _pnoise(rng, size, 128)
    speck = _pnoise(rng, size, 64)
    mid = _fbm(rng, size, 8, 4)
    base = np.array(base_rgb, dtype=np.float64) / 255.0
    fleck_col = np.clip(base * 0.65 + 0.18, 0.0, 1.0)
    fleck_mask = fine > 0.84
    albedo = base[None, None, :] * (0.88 + 0.22 * mid[..., None]) * (0.94 + 0.10 * speck[..., None])
    albedo = np.where(fleck_mask[..., None], fleck_col[None, None, :], albedo)
    height = 0.55 * fine + 0.30 * speck + 0.15 * mid
    ao = 0.86 + 0.14 * mid
    rough = np.clip(0.80 + 0.12 * (1.0 - fine), 0.72, 0.94)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 1.6)


def _mat_playground_red(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    return _mat_playground_epdm((176.0, 60.0, 48.0), rng, size)


def _mat_playground_yellow(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    return _mat_playground_epdm((216.0, 174.0, 56.0), rng, size)


def _mat_court_asphalt(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless NYC acrylic-coated recreational basketball/tennis court asphalt."""
    fine = _pnoise(rng, size, 128)
    mid = _fbm(rng, size, 8, 4)
    wear = _fbm(rng, size, 4, 3)
    base = np.array([56.0, 114.0, 88.0], dtype=np.float64) / 255.0
    scuff = np.array([76.0, 128.0, 102.0], dtype=np.float64) / 255.0
    albedo = (base * (1.0 - 0.25 * wear[..., None]) + scuff * (0.25 * wear[..., None])) * (0.90 + 0.18 * fine[..., None])
    height = 0.65 * fine + 0.35 * mid
    ao = 0.88 + 0.12 * mid
    rough = np.clip(0.74 + 0.14 * (1.0 - wear), 0.64, 0.90)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 1.4)


def _mat_pool_water(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless turquoise public swimming pool water with periodic caustic shimmer & subtle tile grid."""
    t = np.linspace(0.0, 2.0 * np.pi, size, endpoint=False)
    gx, gy = np.meshgrid(t, t)
    caustic = 0.5 + 0.25 * np.sin(3.0 * gx + 2.0 * gy) + 0.25 * np.cos(4.0 * gy - 2.0 * gx)
    ripple = _fbm(rng, size, 8, 4)
    # Subtle underwater ceramic pool grid (offset by half-cell for exact tile wrap)
    cell = max(8, size // 16)
    idx = (np.arange(size) + cell // 2) % cell
    grid_line = (idx < 1)[:, None] | (idx < 1)[None, :]
    base = np.array([48.0, 174.0, 212.0], dtype=np.float64) / 255.0
    bright = np.array([128.0, 224.0, 242.0], dtype=np.float64) / 255.0
    shimmer = np.clip(0.45 * caustic + 0.55 * ripple, 0.0, 1.0)
    albedo = base[None, None, :] * (1.0 - 0.35 * shimmer[..., None]) + bright[None, None, :] * (0.35 * shimmer[..., None])
    albedo = np.where(grid_line[..., None], albedo * 0.92, albedo)
    height = 0.50 * caustic + 0.50 * ripple
    ao = np.full((size, size), 0.98)
    rough = np.clip(0.08 + 0.08 * (1.0 - shimmer), 0.05, 0.20)
    return _pack(albedo, height, ao, rough, np.full((size, size), 0.04), 1.1)


def _mat_rail_ballast(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless crushed granite rail track ballast with rhythmic weathered timber tie bands."""
    gravel_hi = _pnoise(rng, size, 128)
    gravel_mid = _pnoise(rng, size, 64)
    gravel_lo = _fbm(rng, size, 8, 4)
    # Periodic horizontal timber tie bands (4 ties per 4m tile -> 1.0m pitch, offset by half pitch for wrap)
    tie_period = max(8, size // 4)
    row_mod = (np.arange(size) + tie_period // 2) % tie_period
    is_tie = (row_mod < max(3, tie_period // 4))[:, None]
    stone = np.array([116.0, 111.0, 104.0], dtype=np.float64) / 255.0
    tie_col = np.array([72.0, 58.0, 48.0], dtype=np.float64) / 255.0
    ballast_rgb = stone[None, None, :] * (0.72 + 0.34 * gravel_hi[..., None]) * (0.85 + 0.25 * gravel_lo[..., None])
    tie_rgb = tie_col[None, None, :] * (0.85 + 0.22 * gravel_mid[..., None])
    albedo = np.where(is_tie[..., None], tie_rgb, ballast_rgb)
    height = np.where(is_tie, 0.72 + 0.14 * gravel_mid, 0.42 * gravel_hi + 0.38 * gravel_mid + 0.20 * gravel_lo)
    ao = np.where(is_tie, 0.76 + 0.14 * gravel_mid, 0.72 + 0.28 * gravel_hi)
    rough = np.clip(0.90 + 0.08 * (1.0 - gravel_hi), 0.84, 0.98)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.2)


def _mat_bus_lane_red(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless weathered NYC red-terracotta bus-only lane asphalt coating (100% Clean-IP)."""
    fine = _pnoise(rng, size, 128)
    med = _pnoise(rng, size, 32)
    wear = _fbm(rng, size, 6, 4)
    base = np.array([164.0, 54.0, 44.0], dtype=np.float64) / 255.0
    asphalt = np.array([46.0, 46.0, 48.0], dtype=np.float64) / 255.0
    # Subtle tire-wear flecks where dark asphalt shows lightly through red epoxy paint
    paint_mask = np.clip(0.76 + 0.24 * wear - 0.14 * (fine > 0.72), 0.55, 1.0)
    albedo = base[None, None, :] * paint_mask[..., None] + asphalt[None, None, :] * (1.0 - paint_mask[..., None])
    albedo *= 0.90 + 0.16 * fine[..., None]
    height = 0.55 * fine + 0.30 * med + 0.15 * wear
    ao = 0.86 + 0.14 * med
    rough = np.clip(0.78 + 0.14 * fine, 0.72, 0.94)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 1.9)


def _mat_bike_lane_green(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless NYC green bike-path epoxy pavement coating (100% Clean-IP)."""
    fine = _pnoise(rng, size, 128)
    med = _pnoise(rng, size, 32)
    wear = _fbm(rng, size, 6, 4)
    base = np.array([46.0, 136.0, 80.0], dtype=np.float64) / 255.0
    asphalt = np.array([44.0, 46.0, 46.0], dtype=np.float64) / 255.0
    paint_mask = np.clip(0.80 + 0.20 * wear - 0.10 * (fine > 0.76), 0.62, 1.0)
    albedo = base[None, None, :] * paint_mask[..., None] + asphalt[None, None, :] * (1.0 - paint_mask[..., None])
    albedo *= 0.91 + 0.14 * fine[..., None]
    height = 0.52 * fine + 0.32 * med + 0.16 * wear
    ao = 0.88 + 0.12 * med
    rough = np.clip(0.74 + 0.14 * fine, 0.68, 0.90)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 1.7)


def _mat_crosshatch_buffer(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    """Seamless asphalt with crisp diagonal white painted gore/buffer striping for dividers."""
    fine = _pnoise(rng, size, 128)
    wear = _fbm(rng, size, 6, 4)
    asphalt = np.array([40.0, 41.0, 44.0], dtype=np.float64) / 255.0 * (0.86 + 0.24 * fine[..., None])
    paint = np.array([232.0, 232.0, 226.0], dtype=np.float64) / 255.0 * (0.90 + 0.12 * wear[..., None])
    # Exact power-of-two diagonal period with smooth anti-aliased stripe edge for zero-seam tiling!
    period = max(16, size // 4)
    yy, xx = np.mgrid[0:size, 0:size]
    phase = 2.0 * np.pi * ((xx + yy) % period) / float(period)
    stripe_f = np.clip((np.cos(phase) - 0.52) / 0.22, 0.0, 1.0)
    albedo = paint * stripe_f[..., None] + asphalt * (1.0 - stripe_f[..., None])
    height = (0.56 + 0.20 * fine) * stripe_f + (0.45 * fine + 0.25 * wear) * (1.0 - stripe_f)
    ao = 0.94 * stripe_f + (0.84 + 0.14 * fine) * (1.0 - stripe_f)
    rough = np.clip(0.68 + 0.12 * fine, 0.62, 0.84) * stripe_f + np.clip(0.84 + 0.12 * fine, 0.78, 0.96) * (1.0 - stripe_f)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 1.8)


_BUILDERS: dict[str, Callable[[dict, np.random.Generator, int], dict[str, np.ndarray]]] = {
    "WallSurface_Brick": _mat_brick,
    "WallSurface_BrownBrick_Plain": _mat_brown_brick_plain,
    "WallSurface_Brick_Plain": _mat_brick_plain,
    "WallSurface_TanBrick_Plain": _mat_tan_brick_plain,
    "WallSurface_Glass": _mat_glass,
    "WallSurface_Concrete": _mat_concrete,
    "WallSurface_Concrete_Plain": _mat_concrete_plain,
    "Interior_Plaster": _mat_interior_plaster,
    "Interior_Tile": _mat_interior_tile,
    "Interior_Ceiling": _mat_interior_ceiling,
    "RoofSurface_Tar": _mat_tar,
    "RoofSurface_Green": _mat_green_roof,
    "RoofSurface_Shingle": _mat_shingle_roof,
    "Ground_Asphalt": _mat_asphalt,
    "Ground_Grass": _mat_grass,
    "Ground_Concrete": _mat_sidewalk_concrete,
    "Ground_Parking": _mat_parking_lot,
    "Fence_Metal": _mat_fence_metal,
    "WaterSurface": _mat_water,
    "Surface_Playground_Red": _mat_playground_red,
    "Surface_Playground_Yellow": _mat_playground_yellow,
    "Surface_Court_Asphalt": _mat_court_asphalt,
    "Surface_Pool_Water": _mat_pool_water,
    "Surface_Rail_Ballast": _mat_rail_ballast,
    "Surface_BusLane_Red": _mat_bus_lane_red,
    "Surface_BikeLane_Green": _mat_bike_lane_green,
    "Surface_Crosshatch_Buffer": _mat_crosshatch_buffer,
}


# --------------------------------------------------------------------------- public API
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_city_palette(city_profile_path: Path | str, default: str = DEFAULT_PALETTE) -> str:
    """Return the facade palette named by ``facade_palette`` in a city profile."""
    try:
        data = json.loads(Path(city_profile_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    name = data.get("facade_palette", default) if isinstance(data, dict) else default
    return name if name in PALETTES else default


def generate_pbr_palette(
    palette_name: str = DEFAULT_PALETTE,
    out_dir: Path | None = None,
    size: int = 512,
) -> dict[str, Any]:
    """Generate all PBR maps for ``palette_name`` and write ``palette_manifest.json``."""
    if palette_name not in PALETTES:
        raise ValueError(f"Unknown palette {palette_name!r}; choose from {sorted(PALETTES)}")
    if size < 64 or size % 64:
        raise ValueError("size must be a multiple of 64 and >= 64")
    out = Path(out_dir) if out_dir is not None else DEFAULT_OUT_ROOT / palette_name
    out.mkdir(parents=True, exist_ok=True)
    colours = PALETTES[palette_name]

    all_materials = (
        tuple(MATERIAL_ORDER)
        + tuple(LANDSCAPE_MATERIAL_ORDER)
        + tuple(INTERIOR_MATERIAL_ORDER)
        + tuple(SURFACE_MATERIAL_ORDER)
    )
    materials: dict[str, dict[str, Any]] = {}
    for mat in all_materials:
        maps = _BUILDERS[mat](colours, _rng(palette_name, mat), size)
        entry: dict[str, Any] = {"sha256": {}}
        for kind in ("albedo", "normal", "orm"):
            fname = f"{mat}_{kind}.png"
            Image.fromarray(maps[kind], "RGB").save(out / fname, optimize=True)
            entry[kind] = fname
            entry["sha256"][kind] = _sha256(out / fname)
        # Emit calibrated RAGE/Enhanced specular maps for road asphalt & sidewalk concrete
        # (R=specular intensity / damp micro-gloss, G=smoothness 1-roughness, B=Fresnel bias)
        if mat in ENHANCED_SPECULAR_MATERIALS:
            orm = maps["orm"].astype(np.float64) / 255.0
            ao_c = orm[..., 0]
            rough_c = orm[..., 1]
            smooth_c = np.clip(1.0 - rough_c, 0.05, 0.95)
            if mat == "Ground_Asphalt":
                spec_intensity = np.clip(0.18 + 0.42 * smooth_c * ao_c, 0.08, 0.72)
                fresnel = np.full_like(smooth_c, 0.35)
            else:
                spec_intensity = np.clip(0.14 + 0.34 * smooth_c * ao_c, 0.06, 0.60)
                fresnel = np.full_like(smooth_c, 0.28)
            spec_rgb = _to_u8(np.stack([spec_intensity, smooth_c, fresnel], axis=-1))
            sfname = f"{mat}_specular.png"
            Image.fromarray(spec_rgb, "RGB").save(out / sfname, optimize=True)
            entry["specular"] = sfname
            entry["sha256"]["specular"] = _sha256(out / sfname)
        materials[mat] = entry

    manifest = {
        "schema_version": 1,
        "palette": palette_name,
        "size": size,
        "uv_tile_metres": 4.0,
        "normal_convention": "opengl_tangent_space",
        "orm_channels": ["occlusion", "roughness", "metallic"],
        "enhanced_specular_materials": list(ENHANCED_SPECULAR_MATERIALS),
        "license": "procedurally generated, commercially owned",
        "materials": materials,
    }
    manifest_path = out / "palette_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {**manifest, "out_dir": str(out), "manifest_path": str(manifest_path)}


if __name__ == "__main__":
    res = generate_pbr_palette()
    print(f"wrote {len(res['materials']) * 3} maps to {res['out_dir']}")
