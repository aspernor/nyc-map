"""Build real CC0 photogrammetry PBR textures for `nyc_shared_pbr.ytd` (Clean-IP, GTA V authentic).

Sources:
- PolyHaven CC0 1K photogrammetry scans cached under `D:\\nyc-map-build\\cc0_pbr_cache\\`
  and `assets/textures_pbr/` (100% CC0 Public Domain).
- Uses DirectX normal maps (`nor_dx`, flipping green channel on OpenGL `nor_gl` scans)
  so RAGE tangent-space lighting matches native GTA V assets.
- Calibrates albedos to authentic East Coast / Liberty City PBR reflectance values
  (weathered grey NYC sidewalks, dark aggregate asphalt, aged red/brown/tan masonry,
  desaturated urban turf grass, deep Harlem/East River water, dark reflective glass
  with interior room-depth & venetian blind variation).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CC0_CACHE = Path(r"D:\nyc-map-build\cc0_pbr_cache")
DEFAULT_LOCAL_PBR = REPO_ROOT / "assets" / "textures_pbr"
DEFAULT_OUT_PBR_DIR = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"


def _load_rgb(path: Path, size: int) -> np.ndarray:
    img = Image.open(path).convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
    return np.asarray(img, dtype=np.float32) / 255.0


def _load_gray(path: Path, size: int) -> np.ndarray:
    img = Image.open(path).convert("L").resize((size, size), Image.Resampling.LANCZOS)
    return np.asarray(img, dtype=np.float32) / 255.0


def _find_scan_dir(scan_id: str, cache_dir: Path, local_dir: Path) -> Path:
    for root in (cache_dir, local_dir):
        cand = root / scan_id
        if cand.is_dir():
            return cand
    raise FileNotFoundError(f"CC0 scan '{scan_id}' not found in {cache_dir} or {local_dir}")


def _load_scan_maps(
    scan_id: str,
    size: int,
    *,
    cache_dir: Path,
    local_dir: Path,
    tile_repeat: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (albedo_01, normal_dx_01, rough_01) float32 arrays at `size x size`."""
    sdir = _find_scan_dir(scan_id, cache_dir, local_dir)
    diff_p = next((sdir / n for n in ("Diffuse.jpg", "diff_1k.jpg", "Diffuse.png", "diff_1k.png") if (sdir / n).is_file()), None)
    if diff_p is None:
        raise FileNotFoundError(f"Missing diffuse map in {sdir}")

    nor_dx_p = next((sdir / n for n in ("nor_dx.jpg", "nor_dx_1k.jpg", "nor_dx.png") if (sdir / n).is_file()), None)
    nor_gl_p = next((sdir / n for n in ("nor_gl.jpg", "nor_gl_1k.jpg", "nor_gl.png") if (sdir / n).is_file()), None)
    rough_p = next((sdir / n for n in ("Rough.jpg", "rough_1k.jpg", "Rough.png") if (sdir / n).is_file()), None)
    arm_p = next((sdir / n for n in ("arm.jpg", "arm_1k.jpg", "arm.png") if (sdir / n).is_file()), None)

    sub = max(64, size // max(1, tile_repeat))
    alb = _load_rgb(diff_p, sub)
    if nor_dx_p is not None:
        nrm = _load_rgb(nor_dx_p, sub)
    elif nor_gl_p is not None:
        nrm = _load_rgb(nor_gl_p, sub)
        nrm[..., 1] = 1.0 - nrm[..., 1]  # Convert OpenGL +Y normal -> DirectX/GTA V -Y normal
    else:
        nrm = np.dstack([np.full((sub, sub), 0.5), np.full((sub, sub), 0.5), np.ones((sub, sub))]).astype(np.float32)

    if rough_p is not None:
        rgh = _load_gray(rough_p, sub)
    elif arm_p is not None:
        rgh = _load_rgb(arm_p, sub)[..., 1]  # ARM green channel = Roughness
    else:
        rgh = np.full((sub, sub), 0.85, dtype=np.float32)

    if tile_repeat > 1:
        alb = np.tile(alb, (tile_repeat, tile_repeat, 1))[:size, :size, :]
        nrm = np.tile(nrm, (tile_repeat, tile_repeat, 1))[:size, :size, :]
        rgh = np.tile(rgh, (tile_repeat, tile_repeat))[:size, :size]
    return alb, nrm, rgh


def _calibrate_albedo(
    alb: np.ndarray,
    *,
    target_mean: tuple[float, float, float] | None = None,
    contrast: float = 1.0,
    saturation: float = 1.0,
    tint: tuple[float, float, float] | None = None,
    grime_strength: float = 0.0,
    seed: int = 1,
) -> np.ndarray:
    """Grade photogrammetry albedo to authentic weathered NYC reflectance without losing micro-detail."""
    out = alb.copy()
    if saturation != 1.0:
        luma = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
        out = luma[..., None] + (out - luma[..., None]) * saturation
    if contrast != 1.0:
        m = out.mean(axis=(0, 1), keepdims=True)
        out = m + (out - m) * contrast
    if target_mean is not None:
        cur_m = np.maximum(out.mean(axis=(0, 1)), 0.03)
        tgt = np.asarray(target_mean, dtype=np.float32)
        out = out * (tgt / cur_m)[None, None, :]
    if tint is not None:
        out = out * np.asarray(tint, dtype=np.float32)[None, None, :]
    if grime_strength > 0.0:
        h, w = out.shape[:2]
        rng = np.random.default_rng(seed)
        low = rng.uniform(0.0, 1.0, (max(8, h // 32), max(8, w // 32))).astype(np.float32)
        low_img = Image.fromarray((low * 255).astype(np.uint8), mode="L").resize((w, h), Image.Resampling.BICUBIC)
        low_img = low_img.filter(ImageFilter.GaussianBlur(radius=max(2, h // 48)))
        grime = np.asarray(low_img, dtype=np.float32) / 255.0
        # Subtle dark weathered blotches (like NYC soot/tire oil/rain streaks)
        factor = 1.0 - grime_strength * (grime - 0.35).clip(0.0, 1.0)
        out = out * factor[..., None]
    return np.clip(out, 0.02, 0.92)


def _scale_normal_strength(nrm: np.ndarray, strength: float) -> np.ndarray:
    nx = (nrm[..., 0] - 0.5) * strength
    ny = (nrm[..., 1] - 0.5) * strength
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.05, 1.0))
    return np.clip(np.dstack([nx + 0.5, ny + 0.5, nz]), 0.0, 1.0)


def _add_sidewalk_joints(alb: np.ndarray, nrm: np.ndarray, grid_n: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """Subtle NYC 5x5 ft concrete sidewalk control joints + dark joint grime."""
    h, w = alb.shape[:2]
    out_a = alb.copy()
    out_n = nrm.copy()
    step = max(16, h // grid_n)
    for pos in range(0, h, step):
        lo = max(0, pos - 1)
        hi = min(h, pos + 2)
        # Joint groove darkening + subtle curb dirt feather
        out_a[lo:hi, :, :] *= 0.62
        out_a[:, lo:hi, :] *= 0.62
        if pos + 2 < h:
            out_n[pos:pos + 1, :, 1] = np.clip(out_n[pos:pos + 1, :, 1] - 0.25, 0.0, 1.0)
            out_n[pos + 1:pos + 2, :, 1] = np.clip(out_n[pos + 1:pos + 2, :, 1] + 0.25, 0.0, 1.0)
            out_n[:, pos:pos + 1, 0] = np.clip(out_n[:, pos:pos + 1, 0] - 0.25, 0.0, 1.0)
            out_n[:, pos + 1:pos + 2, 0] = np.clip(out_n[:, pos + 1:pos + 2, 0] + 0.25, 0.0, 1.0)
    return np.clip(out_a, 0.02, 0.92), np.clip(out_n, 0.0, 1.0)


def _build_painted_asphalt(
    asph_alb: np.ndarray,
    asph_nrm: np.ndarray,
    asph_rgh: np.ndarray,
    paint_rgb: tuple[float, float, float],
    *,
    paint_opacity: float = 0.68,
    wear: float = 0.24,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Blend weathered traffic/court/playground paint over real photogrammetry asphalt."""
    h, w = asph_alb.shape[:2]
    rng = np.random.default_rng(seed)
    # Paint wears off over high-roughness peaks and macro tire paths
    macro = rng.uniform(0.0, 1.0, (max(8, h // 24), max(8, w // 24))).astype(np.float32)
    macro_arr = np.asarray(
        Image.fromarray((macro * 255).astype(np.uint8), mode="L").resize((w, h), Image.Resampling.BICUBIC),
        dtype=np.float32,
    ) / 255.0
    luma = 0.299 * asph_alb[..., 0] + 0.587 * asph_alb[..., 1] + 0.114 * asph_alb[..., 2]
    micro_grain = np.clip((luma / max(float(luma.mean()), 0.05)), 0.65, 1.25)
    mask = np.clip(paint_opacity - wear * (macro_arr * 0.7 + (1.0 - asph_rgh) * 0.3), 0.20, 0.86)
    paint = np.asarray(paint_rgb, dtype=np.float32)[None, None, :] * micro_grain[..., None]
    out_alb = np.clip(asph_alb * (1.0 - mask[..., None]) + paint * mask[..., None], 0.03, 0.88)
    out_rgh = np.clip(asph_rgh * 0.92 + 0.06, 0.45, 0.96)
    return out_alb, _scale_normal_strength(asph_nrm, 0.75), out_rgh


def _build_nyc_architectural_glass(size: int = 512) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Realistic dark NYC residential/commercial architectural glass with blinds, mullions & depth."""
    img = Image.new("RGB", (size, size), (24, 31, 36))
    draw = ImageDraw.Draw(img)
    rng = np.random.default_rng(42)

    # 2x2 subtle mullion panes with realistic room interior depth behind dark reflective glass
    panes = 2
    pw = size // panes
    ph = size // panes
    frame_w = max(4, size // 64)

    for gy in range(panes):
        for gx in range(panes):
            x0, y0 = gx * pw + frame_w, gy * ph + frame_w
            x1, y1 = (gx + 1) * pw - frame_w, (gy + 1) * ph - frame_w
            # Deep interior room gradient (ceiling darker, subtle warm/cool room tint)
            warm = rng.random() < 0.35
            base = np.array([34, 38, 42] if not warm else [48, 44, 36], dtype=np.float32)
            pane_h = max(1, y1 - y0)
            pane_w = max(1, x1 - x0)
            yy = np.linspace(0.0, 1.0, pane_h, dtype=np.float32)[:, None]
            xx = np.linspace(0.0, 1.0, pane_w, dtype=np.float32)[None, :]
            # Subtle sky reflection gradient + interior room depth
            grad = 0.72 + 0.45 * (1.0 - yy) + 0.12 * np.sin(xx * np.pi)
            pane = np.clip(base[None, None, :] * grad[..., None], 10, 95)

            # Subtle venetian blinds / half-pulled shade in top 30-55% of some panes
            shade_frac = float(rng.uniform(0.22, 0.58))
            shade_h = int(pane_h * shade_frac)
            if shade_h > 4:
                slat = 0.86 + 0.14 * np.sin(np.arange(shade_h, dtype=np.float32) * (np.pi / 3.0))[:, None, None]
                shade_col = np.array([76, 74, 68] if warm else [64, 70, 74], dtype=np.float32)[None, None, :]
                pane[:shade_h] = pane[:shade_h] * 0.45 + (shade_col * slat) * 0.55

            # Subtle interior curtain edges on left/right
            curtain_w = max(3, int(pane_w * rng.uniform(0.08, 0.16)))
            pane[:, :curtain_w] *= 0.72
            pane[:, -curtain_w:] *= 0.72

            # Dust/grime near sill at bottom of pane
            sill_h = max(4, pane_h // 10)
            sill_fade = np.linspace(1.0, 0.58, sill_h, dtype=np.float32)[:, None, None]
            pane[-sill_h:] *= sill_fade

            pane_img = Image.fromarray(np.clip(pane, 8, 120).astype(np.uint8), mode="RGB")
            img.paste(pane_img, (x0, y0))

            # Dark weathered anodized aluminum / steel mullion frame
            draw.rectangle([gx * pw, gy * ph, (gx + 1) * pw - 1, (gy + 1) * ph - 1], outline=(48, 50, 52), width=frame_w)
            # Horizontal double-hung sash bar across middle
            mid_y = (y0 + y1) // 2
            draw.rectangle([x0, mid_y - frame_w // 2, x1, mid_y + frame_w // 2], fill=(44, 46, 48))

    alb = np.asarray(img, dtype=np.float32) / 255.0
    # Flat glossy glass normal + crisp mullion bump
    nrm = np.dstack([np.full((size, size), 0.5), np.full((size, size), 0.5), np.ones((size, size))]).astype(np.float32)
    rgh = np.full((size, size), 0.10, dtype=np.float32)  # High-gloss glass!
    # Mullions are matte
    for gy in range(panes):
        for gx in range(panes):
            x0, y0 = gx * pw, gy * ph
            rgh[y0:y0 + frame_w, :] = 0.72
            rgh[:, x0:x0 + frame_w] = 0.72
            mid_y = y0 + ph // 2
            rgh[mid_y - frame_w // 2:mid_y + frame_w // 2, :] = 0.72
    return alb, nrm, rgh


def _build_nyc_water(size: int = 256, *, is_pool: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Deep realistic East/Harlem River dark teal-slate water or tiled community pool water."""
    rng = np.random.default_rng(101 if not is_pool else 202)
    y, x = np.mgrid[0:size, 0:size].astype(np.float32) / float(size)
    wave = (
        0.5 * np.sin(2.0 * np.pi * (3.0 * x + 2.0 * y))
        + 0.3 * np.sin(2.0 * np.pi * (7.0 * x - 5.0 * y + 0.3))
        + 0.2 * np.cos(2.0 * np.pi * (11.0 * x + 9.0 * y))
    )
    if is_pool:
        base = np.array([0.16, 0.44, 0.56], dtype=np.float32)
        alb = np.clip(base[None, None, :] + 0.04 * wave[..., None], 0.08, 0.68)
    else:
        # Authentic East River / Harlem River dark estuarine blue-green (NOT cartoon cyan!)
        base = np.array([0.09, 0.16, 0.18], dtype=np.float32)
        alb = np.clip(base[None, None, :] + 0.018 * wave[..., None], 0.04, 0.26)
    gx = np.roll(wave, -1, axis=1) - np.roll(wave, 1, axis=1)
    gy = np.roll(wave, -1, axis=0) - np.roll(wave, 1, axis=0)
    nrm = np.clip(np.dstack([0.5 - gx * 0.22, 0.5 - gy * 0.22, np.ones_like(wave)]), 0.0, 1.0)
    rgh = np.full((size, size), 0.08, dtype=np.float32)
    return alb.astype(np.float32), nrm.astype(np.float32), rgh


def _save_material(
    out_dir: Path,
    mat_name: str,
    alb: np.ndarray,
    nrm: np.ndarray,
    rgh: np.ndarray,
    *,
    emit_specular: bool = False,
    spec_intensity: float = 0.30,
    orm_size: int = 64,
) -> None:
    Image.fromarray((np.clip(alb, 0, 1) * 255).astype(np.uint8), mode="RGB").save(out_dir / f"{mat_name}_albedo.png")
    Image.fromarray((np.clip(nrm, 0, 1) * 255).astype(np.uint8), mode="RGB").save(out_dir / f"{mat_name}_normal.png")
    # Compact ORM for Layer 2 glTF compatibility without wasting GTA V YTD space
    rgh_small = np.asarray(
        Image.fromarray((np.clip(rgh, 0, 1) * 255).astype(np.uint8), mode="L").resize((orm_size, orm_size), Image.Resampling.BILINEAR),
        dtype=np.uint8,
    )
    orm_arr = np.dstack([np.full_like(rgh_small, 230), rgh_small, np.zeros_like(rgh_small)])
    Image.fromarray(orm_arr, mode="RGB").save(out_dir / f"{mat_name}_orm.png")
    if emit_specular:
        # GTA V SpecSampler: R=spec intensity, G=gloss (1 - roughness), B=fresnel
        gloss = np.clip(1.0 - rgh, 0.04, 0.92)
        spec_r = np.clip(gloss * spec_intensity, 0.02, 0.85)
        spec_b = np.full_like(gloss, 0.30)
        spec_arr = np.dstack([spec_r, gloss * 0.65, spec_b])
        Image.fromarray((np.clip(spec_arr, 0, 1) * 255).astype(np.uint8), mode="RGB").save(out_dir / f"{mat_name}_specular.png")


def build_cc0_shared_pbr(
    out_pbr_dir: Path = DEFAULT_OUT_PBR_DIR,
    *,
    cc0_cache: Path = DEFAULT_CC0_CACHE,
    local_pbr: Path = DEFAULT_LOCAL_PBR,
    hero_size: int = 512,
    secondary_size: int = 256,
) -> dict[str, Any]:
    out_pbr_dir.mkdir(parents=True, exist_ok=True)
    # Remove any old specular maps that shouldn't exist
    for old_spec in out_pbr_dir.glob("*_specular.png"):
        old_spec.unlink()

    # Load shared base photogrammetry scans once
    asph_alb, asph_nrm, asph_rgh = _load_scan_maps("asphalt_02", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    asph07_alb, asph07_nrm, asph07_rgh = _load_scan_maps("asphalt_07", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    conc_sw_alb, conc_sw_nrm, conc_sw_rgh = _load_scan_maps("concrete_floor_worn_001", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    conc_w_alb, conc_w_nrm, conc_w_rgh = _load_scan_maps("concrete_slab_wall", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    rb1_alb, rb1_nrm, rb1_rgh = _load_scan_maps("red_brick", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    rb2_alb, rb2_nrm, rb2_rgh = _load_scan_maps("brick_wall_001", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    bb_alb, bb_nrm, bb_rgh = _load_scan_maps("brick_wall_04", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    tb_alb, tb_nrm, tb_rgh = _load_scan_maps("yellow_bricks", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    grass_alb, grass_nrm, grass_rgh = _load_scan_maps("leafy_grass", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    tar_alb, tar_nrm, tar_rgh = _load_scan_maps("asphalt_04", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    shng_alb, shng_nrm, shng_rgh = _load_scan_maps("roof_slates_02", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    bal_alb, bal_nrm, bal_rgh = _load_scan_maps("gravel_embedded_concrete", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    plst_alb, plst_nrm, plst_rgh = _load_scan_maps("plastered_wall", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr)
    tile_alb, tile_nrm, tile_rgh = _load_scan_maps("tiled_floor_001", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    met_alb, met_nrm, met_rgh = _load_scan_maps("rusty_metal_04", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr)

    # 1. Ground_Asphalt — authentic gritty weathered NYC roadway asphalt (charcoal with aggregate)
    g_asph_a = _calibrate_albedo(asph_alb, target_mean=(0.20, 0.205, 0.215), contrast=1.18, saturation=0.35, grime_strength=0.18, seed=11)
    _save_material(out_pbr_dir, "Ground_Asphalt", g_asph_a, _scale_normal_strength(asph_nrm, 0.85), asph_rgh, emit_specular=True, spec_intensity=0.32)

    # 2. Ground_Parking — slightly worn lot asphalt
    g_park_a = _calibrate_albedo(asph07_alb, target_mean=(0.23, 0.235, 0.24), contrast=1.15, saturation=0.35, grime_strength=0.22, seed=12)
    _save_material(out_pbr_dir, "Ground_Parking", g_park_a, _scale_normal_strength(asph07_nrm, 0.85), asph07_rgh)

    # 3. Ground_Concrete — authentic weathered NYC grey concrete sidewalk slabs (NOT blinding white!)
    g_conc_a = _calibrate_albedo(conc_sw_alb, target_mean=(0.47, 0.46, 0.44), contrast=1.18, saturation=0.45, grime_strength=0.20, seed=13)
    g_conc_a, g_conc_n = _add_sidewalk_joints(g_conc_a, _scale_normal_strength(conc_sw_nrm, 0.80), grid_n=2)
    _save_material(out_pbr_dir, "Ground_Concrete", g_conc_a, g_conc_n, np.clip(conc_sw_rgh * 1.05, 0.65, 0.98), emit_specular=True, spec_intensity=0.12)

    # 4. Ground_Grass — authentic East Coast urban park turf (desaturated olive/forest green, zero Perlin blobs!)
    g_grass_a = _calibrate_albedo(grass_alb, target_mean=(0.23, 0.31, 0.16), contrast=1.12, saturation=0.82, grime_strength=0.15, seed=14)
    _save_material(out_pbr_dir, "Ground_Grass", g_grass_a, _scale_normal_strength(grass_nrm, 0.75), np.clip(grass_rgh, 0.78, 0.98))

    # 5. WallSurface_Brick & WallSurface_Brick_Plain — weathered NYC red brick (real mortar & soot!)
    w_rb_a = _calibrate_albedo(rb1_alb, target_mean=(0.38, 0.21, 0.17), contrast=1.15, saturation=0.82, grime_strength=0.18, seed=21)
    _save_material(out_pbr_dir, "WallSurface_Brick", w_rb_a, _scale_normal_strength(rb1_nrm, 0.85), np.clip(rb1_rgh, 0.75, 0.98))
    w_rbp_a = _calibrate_albedo(rb2_alb, target_mean=(0.41, 0.24, 0.19), contrast=1.12, saturation=0.78, grime_strength=0.20, seed=22)
    _save_material(out_pbr_dir, "WallSurface_Brick_Plain", w_rbp_a, _scale_normal_strength(rb2_nrm, 0.85), np.clip(rb2_rgh, 0.75, 0.98))

    # 6. WallSurface_BrownBrick_Plain — classic Harlem/Bronx dark brown tenement & NYCHA brick
    w_bb_a = _calibrate_albedo(bb_alb, target_mean=(0.31, 0.23, 0.19), contrast=1.15, saturation=0.75, grime_strength=0.20, seed=23)
    _save_material(out_pbr_dir, "WallSurface_BrownBrick_Plain", w_bb_a, _scale_normal_strength(bb_nrm, 0.85), np.clip(bb_rgh, 0.78, 0.98))

    # 7. WallSurface_TanBrick_Plain — iconic buff/tan NYCHA project masonry
    w_tb_a = _calibrate_albedo(tb_alb, target_mean=(0.50, 0.44, 0.35), contrast=1.10, saturation=0.72, grime_strength=0.18, seed=24)
    _save_material(out_pbr_dir, "WallSurface_TanBrick_Plain", w_tb_a, _scale_normal_strength(tb_nrm, 0.80), np.clip(tb_rgh, 0.78, 0.98))

    # 8. WallSurface_Concrete & Plain — weathered NYC cast concrete / limestone trim (gritty mid-grey!)
    w_c_a = _calibrate_albedo(conc_w_alb, target_mean=(0.49, 0.48, 0.45), contrast=1.15, saturation=0.45, grime_strength=0.20, seed=25)
    _save_material(out_pbr_dir, "WallSurface_Concrete", w_c_a, _scale_normal_strength(conc_w_nrm, 0.80), np.clip(conc_w_rgh, 0.75, 0.98))
    w_cp_a = _calibrate_albedo(conc_sw_alb, target_mean=(0.46, 0.45, 0.43), contrast=1.12, saturation=0.40, grime_strength=0.22, seed=26)
    _save_material(out_pbr_dir, "WallSurface_Concrete_Plain", w_cp_a, _scale_normal_strength(conc_sw_nrm, 0.75), np.clip(conc_sw_rgh, 0.75, 0.98))

    # 9. WallSurface_Glass — dark reflective architectural glass with venetian blinds & mullions
    g_alb, g_nrm, g_rgh = _build_nyc_architectural_glass(hero_size)
    _save_material(out_pbr_dir, "WallSurface_Glass", g_alb, g_nrm, g_rgh, emit_specular=True, spec_intensity=0.88)

    # 10. Roofs & Ballast
    r_tar_a = _calibrate_albedo(tar_alb, target_mean=(0.18, 0.185, 0.19), contrast=1.18, saturation=0.25, grime_strength=0.24, seed=31)
    _save_material(out_pbr_dir, "RoofSurface_Tar", r_tar_a, _scale_normal_strength(tar_nrm, 0.85), np.clip(tar_rgh, 0.78, 0.98))
    r_sh_a = _calibrate_albedo(shng_alb, target_mean=(0.21, 0.21, 0.22), contrast=1.15, saturation=0.35, grime_strength=0.16, seed=32)
    _save_material(out_pbr_dir, "RoofSurface_Shingle", r_sh_a, _scale_normal_strength(shng_nrm, 0.90), np.clip(shng_rgh, 0.72, 0.96))
    r_grn_a = _calibrate_albedo(grass_alb[::2, ::2], target_mean=(0.20, 0.27, 0.15), contrast=1.08, saturation=0.75)
    _save_material(out_pbr_dir, "RoofSurface_Green", r_grn_a, _scale_normal_strength(grass_nrm[::2, ::2], 0.70), grass_rgh[::2, ::2])
    bal_a = _calibrate_albedo(bal_alb, target_mean=(0.34, 0.32, 0.29), contrast=1.22, saturation=0.55, grime_strength=0.22, seed=33)
    _save_material(out_pbr_dir, "Surface_Rail_Ballast", bal_a, _scale_normal_strength(bal_nrm, 0.95), np.clip(bal_rgh, 0.80, 0.98))

    # 11. Weathered Painted Urban Surfaces (real asphalt grain underneath faded NYC street paint!)
    asph_s = g_asph_a[::2, ::2]
    asph_sn = asph_nrm[::2, ::2]
    asph_sr = asph_rgh[::2, ::2]
    for mat_name, rgb, opac, sd in [
        ("Surface_BikeLane_Green", (0.17, 0.38, 0.22), 0.72, 41),
        ("Surface_BusLane_Red", (0.44, 0.16, 0.14), 0.72, 42),
        ("Surface_Court_Asphalt", (0.18, 0.32, 0.25), 0.66, 43),
        ("Surface_Playground_Red", (0.46, 0.21, 0.18), 0.70, 44),
        ("Surface_Playground_Yellow", (0.56, 0.45, 0.20), 0.68, 45),
        ("Surface_Crosshatch_Buffer", (0.50, 0.49, 0.46), 0.55, 46),
    ]:
        pa, pn, pr = _build_painted_asphalt(asph_s, asph_sn, asph_sr, rgb, paint_opacity=opac, wear=0.24, seed=sd)
        _save_material(out_pbr_dir, mat_name, pa, pn, pr)

    # 12. Interiors & Metal Fences & Water
    i_plst_a = _calibrate_albedo(plst_alb, target_mean=(0.68, 0.66, 0.61), contrast=1.08, saturation=0.60, grime_strength=0.10, seed=51)
    _save_material(out_pbr_dir, "Interior_Plaster", i_plst_a, _scale_normal_strength(plst_nrm, 0.55), np.clip(plst_rgh, 0.75, 0.96))
    i_ceil_a = _calibrate_albedo(plst_alb, target_mean=(0.74, 0.73, 0.70), contrast=1.02, saturation=0.35)
    _save_material(out_pbr_dir, "Interior_Ceiling", i_ceil_a, _scale_normal_strength(plst_nrm, 0.35), np.full_like(plst_rgh, 0.88))
    i_tile_a = _calibrate_albedo(tile_alb, target_mean=(0.56, 0.54, 0.50), contrast=1.10, saturation=0.55, grime_strength=0.14, seed=52)
    _save_material(out_pbr_dir, "Interior_Tile", i_tile_a, _scale_normal_strength(tile_nrm, 0.65), np.clip(tile_rgh * 0.75, 0.30, 0.85))
    f_met_a = _calibrate_albedo(met_alb, target_mean=(0.22, 0.23, 0.24), contrast=1.15, saturation=0.35, grime_strength=0.20, seed=53)
    _save_material(out_pbr_dir, "Fence_Metal", f_met_a, _scale_normal_strength(met_nrm, 0.80), np.clip(met_rgh * 0.75, 0.35, 0.85))

    w_a, w_n, w_r = _build_nyc_water(secondary_size, is_pool=False)
    _save_material(out_pbr_dir, "WaterSurface", w_a, w_n, w_r)
    pw_a, pw_n, pw_r = _build_nyc_water(secondary_size, is_pool=True)
    _save_material(out_pbr_dir, "Surface_Pool_Water", pw_a, pw_n, pw_r)

    png_count = len(list(out_pbr_dir.glob("*.png")))
    return {"out_pbr_dir": str(out_pbr_dir), "png_count": png_count, "hero_size": hero_size, "secondary_size": secondary_size}


def main() -> int:
    parser = argparse.ArgumentParser(description="Build CC0 photogrammetry PBR textures and compile nyc_shared_pbr.ytd.")
    parser.add_argument("--hero-size", type=int, default=512)
    parser.add_argument("--secondary-size", type=int, default=256)
    parser.add_argument("--compile-ytd", action="store_true", help="Also force-recompile builds/fivem_wave1/[base]/nyc_shared_pbr.")
    parser.add_argument("--stage-fx", action="store_true", help="Copy compiled nyc_shared_pbr to FXServer.")
    args = parser.parse_args()

    res = build_cc0_shared_pbr(hero_size=args.hero_size, secondary_size=args.secondary_size)
    print(f"[CC0 PBR] Generated {res['png_count']} PNG maps in {res['out_pbr_dir']} (hero={args.hero_size}px)")

    if args.compile_ytd:
        import shutil
        import sys
        sys.path.insert(0, str(REPO_ROOT))
        from targets.fivem_gtav.compiler.compile_fivem import compile_shared_pbr_resource

        out_root = REPO_ROOT / "builds" / "fivem_wave1"
        base_dir = out_root / "[base]" / "nyc_shared_pbr"
        if base_dir.exists():
            shutil.rmtree(base_dir)
        rep = compile_shared_pbr_resource(DEFAULT_OUT_PBR_DIR, out_root, game="gta5_enhanced")
        print(f"[YTD] Compiled {rep['shared_txd']}: {rep['ytd_bytes']/(1024*1024):.2f} MB ({rep['texture_count']} textures)")
        if args.stage_fx:
            fx_dst = Path(r"D:\nyc-map-build\fxserver\server-data\resources\[wave1]\[base]\nyc_shared_pbr")
            if fx_dst.exists():
                shutil.rmtree(fx_dst)
            shutil.copytree(base_dir, fx_dst)
            print(f"[STAGE] Copied -> {fx_dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
