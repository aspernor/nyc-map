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
        # Periodic (seamless) low-frequency blotches so the 4 m world-planar tile never shows a seam
        grime = periodic_noise(h, w, seed=seed, max_freq=12, power=1.3)
        # Subtle dark weathered blotches (like NYC soot/tire oil/rain streaks)
        factor = 1.0 - grime_strength * (grime - 0.35).clip(0.0, 1.0)
        out = out * factor[..., None]
    return np.clip(out, 0.02, 0.92)


def periodic_noise(h: int, w: int, *, seed: int, max_freq: int = 12, power: float = 1.3, min_freq: int = 1) -> np.ndarray:
    """Seamlessly tileable band-limited noise in [0, 1] (spectral synthesis on integer frequencies)."""
    rng = np.random.default_rng(seed)
    ky = np.fft.fftfreq(h) * h
    kx = np.fft.rfftfreq(w) * w
    k = np.sqrt(ky[:, None] ** 2 + kx[None, :] ** 2)
    band = (k >= min_freq) & (k <= max_freq)
    amp = np.where(band, 1.0 / np.maximum(k, 1.0) ** power, 0.0)
    phase = rng.uniform(0.0, 2.0 * np.pi, amp.shape)
    spec = amp * np.exp(1j * phase)
    field = np.fft.irfft2(spec, s=(h, w))
    lo, hi = float(field.min()), float(field.max())
    return ((field - lo) / max(hi - lo, 1e-9)).astype(np.float32)


def _wrapped_disc_mask(h: int, w: int, centers: np.ndarray, radii: np.ndarray, *, softness: float = 1.0) -> np.ndarray:
    """Max-combined soft discs drawn with wrap-around so the result tiles seamlessly."""
    mask = np.zeros((h, w), dtype=np.float32)
    for (cy, cx), r in zip(centers, radii):
        rr = int(np.ceil(r + 2.0 * softness)) + 1
        ys = np.arange(int(cy) - rr, int(cy) + rr + 1)
        xs = np.arange(int(cx) - rr, int(cx) + rr + 1)
        dy = (ys - cy)[:, None]
        dx = (xs - cx)[None, :]
        d = np.sqrt(dy * dy + dx * dx)
        disc = np.clip((r - d) / max(softness, 1e-3) + 0.5, 0.0, 1.0).astype(np.float32)
        yi = np.mod(ys, h)[:, None]
        xi = np.mod(xs, w)[None, :]
        mask[yi, xi] = np.maximum(mask[yi, xi], disc)
    return mask


def add_sidewalk_stains(alb: np.ndarray, *, seed: int = 101, px_per_m: float = 128.0) -> np.ndarray:
    """Stained grey NYC sidewalk: flattened gum spots, faint drip stains & soot drift (all seamless)."""
    h, w = alb.shape[:2]
    rng = np.random.default_rng(seed)
    out = alb.astype(np.float32).copy()
    # Broad soot/rain drift (+-8%) and soft mid-frequency water staining
    drift = periodic_noise(h, w, seed=seed + 1, max_freq=6, power=1.1)
    water = periodic_noise(h, w, seed=seed + 2, min_freq=8, max_freq=28, power=1.0)
    out *= (0.92 + 0.16 * drift)[..., None]
    out *= (1.0 - 0.10 * np.clip((water - 0.60) * 3.0, 0.0, 1.0))[..., None]
    # Flattened gum spots: ~10 per m^2, 0.7-2.0 cm radius, varied darkness
    area_m2 = (h / px_per_m) * (w / px_per_m)
    n_gum = int(10.0 * area_m2)
    centers = np.column_stack([rng.uniform(0, h, n_gum), rng.uniform(0, w, n_gum)])
    radii = rng.uniform(0.007, 0.020, n_gum) * px_per_m
    gum = _wrapped_disc_mask(h, w, centers, radii, softness=0.7)
    tone = periodic_noise(h, w, seed=seed + 3, min_freq=20, max_freq=60, power=0.5)
    out *= (1.0 - (0.14 + 0.16 * tone) * gum)[..., None]
    # A couple of faint, irregular drip stains (0.12-0.30 m), shaped by the water field
    n_drip = max(2, int(0.35 * area_m2))
    centers_d = np.column_stack([rng.uniform(0, h, n_drip), rng.uniform(0, w, n_drip)])
    radii_d = rng.uniform(0.12, 0.30, n_drip) * px_per_m
    drip = _wrapped_disc_mask(h, w, centers_d, radii_d, softness=0.10 * px_per_m)
    out *= (1.0 - 0.09 * drip * np.clip(0.3 + water, 0.0, 1.0))[..., None]
    return np.clip(out, 0.02, 0.92)


def _draw_wrapped_crack(mask: np.ndarray, rng: np.random.Generator, length_px: float, width_px: float) -> None:
    """Low-curvature random-walk crack (sealed tar snake) stamped with wrap-around."""
    h, w = mask.shape
    y, x = rng.uniform(0, h), rng.uniform(0, w)
    heading = rng.uniform(0.0, 2.0 * np.pi)
    steps = int(length_px / 1.5)
    r = int(np.ceil(width_px)) + 1
    oy, ox = np.mgrid[-r:r + 1, -r:r + 1]
    stamp = np.clip(width_px * 0.5 + 0.5 - np.sqrt(oy * oy + ox * ox), 0.0, 1.0).astype(np.float32)
    for _ in range(steps):
        heading += rng.normal(0.0, 0.10)
        y += 1.5 * np.sin(heading)
        x += 1.5 * np.cos(heading)
        yi = np.mod(np.arange(int(y) - r, int(y) + r + 1), h)[:, None]
        xi = np.mod(np.arange(int(x) - r, int(x) + r + 1), w)[None, :]
        mask[yi, xi] = np.maximum(mask[yi, xi], stamp)


def add_asphalt_wear(
    alb: np.ndarray, rgh: np.ndarray, *, seed: int = 111, px_per_m: float = 128.0
) -> tuple[np.ndarray, np.ndarray]:
    """Seamless NYC roadway asphalt variation: a soft utility-cut patch, tar-snake crack seals & polish.

    Lane-aligned tire tracks cannot live in this world-planar tile (it does not know road direction);
    they are drawn as `nyc_decal_tire_lanes` strips along each travel lane by the slot decal compiler.
    """
    h, w = alb.shape[:2]
    rng = np.random.default_rng(seed)
    out = alb.astype(np.float32).copy()
    r_out = rgh.astype(np.float32).copy()
    # Macro tonal breakup (+-8%) - polished vs. raveled aggregate areas
    macro = periodic_noise(h, w, seed=seed + 1, max_freq=5, power=1.0)
    out *= (0.92 + 0.16 * macro)[..., None]
    r_out = np.clip(r_out * (1.04 - 0.10 * macro), 0.35, 0.98)
    # One soft-edged utility-cut patch per tile: slightly darker fresh fill with a thin sealed seam
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    ph_, pw_ = rng.uniform(0.7, 1.3) * px_per_m, rng.uniform(1.0, 2.0) * px_per_m
    y0, x0 = rng.uniform(0, h), rng.uniform(0, w)
    dy = np.mod(yy - y0, h)
    dx = np.mod(xx - x0, w)
    inside = np.clip(np.minimum(np.minimum(dy, ph_ - dy), np.minimum(dx, pw_ - dx)) / 6.0, 0.0, 1.0)
    inside = inside * ((dy < ph_) & (dx < pw_))
    seam = ((dy < ph_ + 1.5) & (dx < pw_ + 1.5)).astype(np.float32) * (1.0 - np.clip(np.minimum(np.minimum(dy, ph_ - dy), np.minimum(dx, pw_ - dx)), 0.0, 1.0))
    out *= (1.0 - 0.10 * inside)[..., None]
    out *= (1.0 - 0.35 * np.clip(seam, 0.0, 1.0))[..., None]
    # Tar-snake crack sealant: a few long, gently wandering glossy black runs
    snake = np.zeros((h, w), dtype=np.float32)
    for _ in range(4):
        _draw_wrapped_crack(snake, rng, rng.uniform(0.8, 2.4) * px_per_m, rng.uniform(2.5, 4.5))
    out *= (1.0 - 0.50 * snake)[..., None]
    r_out = np.clip(r_out - 0.35 * snake, 0.30, 0.98)
    return np.clip(out, 0.02, 0.92), r_out


def build_tire_lane_decal(h: int = 256, w: int = 512, *, seed: int = 121) -> np.ndarray:
    """RGBA lane decal (u along the lane, v across a ~3 m lane): two polished wheel tracks + oil drip line."""
    v = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    long_n = periodic_noise(h, w, seed=seed, min_freq=1, max_freq=10, power=1.0)
    fine_n = periodic_noise(h, w, seed=seed + 1, min_freq=10, max_freq=60, power=0.6)
    track = np.exp(-((v - 0.22) ** 2) / (2 * 0.055 ** 2)) + np.exp(-((v - 0.78) ** 2) / (2 * 0.055 ** 2))
    drip_line = np.exp(-((v - 0.50) ** 2) / (2 * 0.045 ** 2)) * np.clip((fine_n - 0.52) * 4.0, 0.0, 1.0)
    alpha = np.clip(track * (0.34 + 0.26 * long_n) + drip_line * 0.38, 0.0, 0.62)
    edge = np.clip(np.minimum(v, 1.0 - v) * 12.0, 0.0, 1.0)  # fade out at the lane edges
    alpha = alpha * edge
    base = 0.055 + 0.02 * fine_n
    return np.dstack([base, base, base * 1.04, alpha]).astype(np.float32)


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
    max_mask: float = 0.86,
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
    mask = np.clip(paint_opacity - wear * (macro_arr * 0.7 + (1.0 - asph_rgh) * 0.3), 0.20, max_mask)
    paint = np.asarray(paint_rgb, dtype=np.float32)[None, None, :] * micro_grain[..., None]
    out_alb = np.clip(asph_alb * (1.0 - mask[..., None]) + paint * mask[..., None], 0.03, 0.88)
    out_rgh = np.clip(asph_rgh * 0.92 + 0.06, 0.45, 0.96)
    return out_alb, _scale_normal_strength(asph_nrm, 0.75), out_rgh


ROAD_MARKING_TARGET_RGB = (0.80, 0.785, 0.745)  # between #C8C4BA and #D4D0C6


def build_road_marking_paint(asph_alb: np.ndarray, asph_nrm: np.ndarray, asph_rgh: np.ndarray, *, seed: int = 47) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Muted weathered off-white road paint: asphalt grain shows through worn spots; the mean albedo is
    calibrated onto `ROAD_MARKING_TARGET_RGB`."""
    pa, pn, pr = _build_painted_asphalt(asph_alb, asph_nrm, asph_rgh, (0.86, 0.85, 0.81), paint_opacity=0.97, wear=0.12, seed=seed, max_mask=0.95)
    gain = np.asarray(ROAD_MARKING_TARGET_RGB, dtype=np.float32) / np.maximum(pa.reshape(-1, 3).mean(axis=0), 1e-3)
    pa = np.clip(pa * gain[None, None, :], 0.03, 0.90)
    return pa, _scale_normal_strength(pn, 0.6), np.clip(pr * 0.85 + 0.08, 0.45, 0.9)


YARD_PAVING_TARGET_RGB = (0.315, 0.300, 0.272)


def build_yard_paving(alb: np.ndarray, nrm: np.ndarray, rgh: np.ndarray, *, px_per_m: float = 128.0,
                      seed: int = 15) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Weathered backyard concrete: warm grey-tan, low-frequency soil/leaf-litter blotches, slabs with
    dark dirt-filled joints over exposed-aggregate concrete. Never the clean street sidewalk slab (bx_rpt yards read as one grey plaza)."""
    a = _calibrate_albedo(alb, target_mean=YARD_PAVING_TARGET_RGB, contrast=1.05, saturation=0.30, grime_strength=0.30, seed=seed)
    a = add_sidewalk_stains(a, seed=seed + 90, px_per_m=px_per_m)
    h, w = a.shape[:2]
    rng = np.random.default_rng(seed)
    # seamless low-frequency blotches (sum of integer-period cosines) -> brown soil / leaf-litter tint
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    field = np.zeros((h, w), np.float32)
    for _ in range(6):
        kx, ky = rng.integers(1, 4), rng.integers(1, 4)
        field += np.cos(2 * np.pi * (kx * xx / w + ky * yy / h) + rng.uniform(0, 2 * np.pi)).astype(np.float32)
    field = np.clip((field / 6.0 + 0.15) * 2.2, 0.0, 1.0)[..., None]
    tint = np.array([0.255, 0.230, 0.180], np.float32)
    a = np.clip(a * (1.0 - 0.38 * field) + tint * 0.38 * field, 0.0, 1.0)
    a, n = _add_sidewalk_joints(a, _scale_normal_strength(nrm, 0.70), grid_n=2)
    mean = a.reshape(-1, 3).mean(axis=0)
    a = np.clip(a * (np.array(YARD_PAVING_TARGET_RGB, np.float32) / np.maximum(mean, 1e-4)), 0.0, 1.0)
    return a.astype(np.float32), n, np.clip(rgh * 1.08, 0.70, 0.98)


def build_lap_siding(
    base_alb: np.ndarray,
    base_nrm: np.ndarray,
    base_rgh: np.ndarray,
    *,
    target_mean: tuple[float, float, float],
    courses: int = 20,
    seed: int = 61,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Painted clapboard / vinyl lap siding over a 4 m world tile: `courses` horizontal boards (0.2 m),
    each with a shadowed drip lip, faint vertical butt joints, and a weathered paint film."""
    h, w = base_alb.shape[:2]
    v = (np.arange(h, dtype=np.float32) + 0.5) / h * courses
    frac = v - np.floor(v)  # 0 at a board's top edge, 1 at its bottom lip
    # board profile: thin at the top, thick at the lip (tilted face) + hard shadow under the lip
    slope = np.where(frac < 0.88, 0.45, -3.2).astype(np.float32)
    shade = np.where(frac < 0.88, 0.92 + 0.10 * frac, 0.55).astype(np.float32)
    rng = np.random.default_rng(seed)
    joints = np.ones((h, w), dtype=np.float32)
    rows = np.floor(v).astype(int)
    for r in range(courses):
        for _ in range(2):
            x = int(rng.integers(0, w))
            joints[rows == r, max(0, x - 1):x + 1] = 0.82
    paint = _calibrate_albedo(base_alb, target_mean=target_mean, contrast=0.55, saturation=0.15, grime_strength=0.18, seed=seed)
    alb = np.clip(paint * (shade[:, None] * joints)[..., None], 0.02, 0.92)
    alb = alb * (np.asarray(target_mean, dtype=np.float32) / np.maximum(alb.mean(axis=(0, 1)), 0.03))[None, None, :]
    fine = _scale_normal_strength(base_nrm, 0.25)
    ny = np.clip(fine[..., 1] - 0.5 + 0.16 * slope[:, None], -0.7, 0.7)
    nx = (fine[..., 0] - 0.5) + 0.25 * (1.0 - joints)
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.05, 1.0))
    nrm = np.clip(np.dstack([nx + 0.5, ny + 0.5, nz]), 0.0, 1.0)
    rgh = np.clip(0.62 + 0.25 * (base_rgh - base_rgh.mean()), 0.5, 0.85)
    return np.clip(alb, 0.02, 0.92), nrm, rgh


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
    spec_size: int | None = None,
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
        spec_img = Image.fromarray((np.clip(spec_arr, 0, 1) * 255).astype(np.uint8), mode="RGB")
        if spec_size and spec_img.size[0] > spec_size:
            # Matte masonry/roof spec is low-frequency: a quarter-area map keeps the shared TXD in budget
            spec_img = spec_img.resize((spec_size, spec_size), Image.Resampling.BILINEAR)
        spec_img.save(out_dir / f"{mat_name}_specular.png")


GROUND_SPEC_SIZE = 256
VARIANT_SIZE = 256
GROUND_NEW_SIZE = 256


def _resize_rgb(a: np.ndarray, size: int) -> np.ndarray:
    if a.shape[0] == size and a.shape[1] == size:
        return a
    img = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8), mode="RGB").resize((size, size), Image.Resampling.LANCZOS)
    return np.asarray(img, dtype=np.float32) / 255.0


def _save_albedo_variant(out_dir: Path, mat_name: str, alb: np.ndarray, size: int) -> None:
    """Albedo-only grammar variant: the RAGE compiler binds the parent's normal/spec (SHARED_MAP_PARENT)."""
    a = _resize_rgb(alb, size)
    Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8), mode="RGB").save(out_dir / f"{mat_name}_albedo.png")
    for suffix in ("normal", "specular"):
        stale = out_dir / f"{mat_name}_{suffix}.png"
        if stale.is_file():
            stale.unlink()
    orm = np.dstack([np.full((64, 64), 230, np.uint8), np.full((64, 64), 220, np.uint8), np.zeros((64, 64), np.uint8)])
    Image.fromarray(orm, mode="RGB").save(out_dir / f"{mat_name}_orm.png")


def _height_to_normal(hgt: np.ndarray, strength: float) -> np.ndarray:
    """Seamless DirectX tangent-space normal (green = -dh/drow) from a wrapped height field."""
    dx = 0.5 * (np.roll(hgt, -1, axis=1) - np.roll(hgt, 1, axis=1))
    dy = 0.5 * (np.roll(hgt, -1, axis=0) - np.roll(hgt, 1, axis=0))
    nx, ny, nz = -dx * strength, -dy * strength, np.ones_like(hgt)
    ln = np.sqrt(nx * nx + ny * ny + nz * nz)
    return np.clip(np.dstack([nx / ln, ny / ln, nz / ln]) * 0.5 + 0.5, 0.0, 1.0).astype(np.float32)


def _to_mean(a: np.ndarray, target: tuple[float, float, float]) -> np.ndarray:
    m = np.maximum(a.reshape(-1, 3).mean(axis=0), 1e-4)
    return np.clip(a * (np.asarray(target, np.float32) / m)[None, None, :], 0.02, 0.92)


def _stone_field(size: int, *, n: int, r_lo: float, r_hi: float, seed: int, softness: float = 1.2) -> tuple[np.ndarray, np.ndarray]:
    """(height, per-stone tone) of max-combined wrapped discs: pebbles, riprap, chips."""
    rng = np.random.default_rng(seed)
    centers = rng.uniform(0, size, (n, 2))
    radii = rng.uniform(r_lo, r_hi, n)
    hgt = np.zeros((size, size), np.float32)
    tone = np.full((size, size), 0.5, np.float32)
    for (cy, cx), r, t in zip(centers, radii, rng.uniform(0.0, 1.0, n)):
        disc = _wrapped_disc_mask(size, size, np.array([[cy, cx]]), np.array([r]), softness=softness)
        dome = np.sqrt(np.clip(disc, 0, 1))
        upd = dome > hgt
        hgt = np.where(upd, dome, hgt)
        tone = np.where(upd & (disc > 0.5), t, tone)
    return hgt, tone


def _voronoi_stones(size: int, *, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """(height, tone) of wrapped Voronoi cells: flat-topped angular stones, dark gaps at the borders."""
    rng = np.random.default_rng(seed)
    pts = rng.uniform(0, size, (n, 2))
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    best = np.full((size, size), 1e9, np.float32)
    second = np.full((size, size), 1e9, np.float32)
    tone = np.zeros((size, size), np.float32)
    for (py, px), t in zip(pts, rng.uniform(0.0, 1.0, n)):
        dy = (yy - py + size / 2) % size - size / 2
        dx = (xx - px + size / 2) % size - size / 2
        d = np.sqrt(dx * dx + dy * dy)
        upd = d < best
        second = np.where(upd, best, np.minimum(second, d))
        best = np.where(upd, d, best)
        tone = np.where(upd, t, tone)
    gap = second - best
    hgt = np.clip(gap / 6.0, 0.0, 1.0) ** 0.5
    return hgt.astype(np.float32), tone


def build_grammar_materials(out_dir: Path, *, sources: dict[str, np.ndarray], variant_size: int = VARIANT_SIZE,
                            ground_size: int = GROUND_NEW_SIZE) -> list[str]:
    """Grammar materials (see `src/gis/ground_grammar.py` MATERIAL_MEAN_RGB / SHARED_MAP_PARENT)."""
    import sys as _sys

    if str(REPO_ROOT) not in _sys.path:
        _sys.path.insert(0, str(REPO_ROOT))
    from src.gis.ground_grammar import MATERIAL_MEAN_RGB as MEAN

    made: list[str] = []
    # Facade families: same scan + grading as the parent (UV-aligned with the parent's normal map)
    for name, src, contrast, sat, grime, seed in (
        ("WallSurface_Stucco_Peach", "conc_sw", 0.80, 0.55, 0.22, 71),
        ("WallSurface_Stucco_Cream", "conc_sw", 0.80, 0.45, 0.20, 72),
        ("WallSurface_Limestone", "conc_sw", 1.05, 0.40, 0.24, 73),
        ("WallSurface_Brownstone", "conc_sw", 1.10, 0.60, 0.28, 74),
        ("WallSurface_Masonry_Charcoal", "conc_w", 1.10, 0.20, 0.24, 75),
        ("RoofSurface_Membrane_Weathered", "tar", 0.80, 0.06, 0.32, 76),
        ("RoofSurface_Shingle_Charcoal", "shingle", 1.15, 0.20, 0.16, 77),
        ("RoofSurface_Shingle_Grey", "shingle", 1.10, 0.10, 0.16, 78),
        ("RoofSurface_Shingle_Terracotta", "shingle", 1.10, 0.55, 0.16, 79),
    ):
        a = _calibrate_albedo(sources[src], target_mean=MEAN[name], contrast=contrast, saturation=sat, grime_strength=grime, seed=seed)
        _save_albedo_variant(out_dir, name, _to_mean(a, MEAN[name]), variant_size)
        made.append(name)
    # Warm tan lap siding: Siding_White's boards (same seed -> same joints as the shared normal map)
    st_a, _, _ = build_lap_siding(sources["conc_sw"], sources["conc_sw_nrm"], sources["conc_sw_rgh"],
                                  target_mean=MEAN["WallSurface_Siding_Tan"], seed=61)
    _save_albedo_variant(out_dir, "WallSurface_Siding_Tan", st_a, variant_size)
    made.append("WallSurface_Siding_Tan")

    # Lawns: Ground_Grass scan, muted with path-edge wear (lawn) / darker and patchy (yard turf)
    g = sources["grass"]
    sz = g.shape[0]
    wear = periodic_noise(sz, sz, seed=81, max_freq=5, power=1.6)
    lawn = _calibrate_albedo(g, target_mean=MEAN["Ground_Lawn"], contrast=1.10, saturation=0.48, grime_strength=0.16, seed=82)
    straw = np.array([0.36, 0.32, 0.22], np.float32)
    k = np.clip((wear - 0.55) * 1.8, 0.0, 0.42)[..., None]
    _save_albedo_variant(out_dir, "Ground_Lawn", _to_mean(lawn * (1 - k) + straw * k, MEAN["Ground_Lawn"]), variant_size)
    patch = periodic_noise(sz, sz, seed=83, max_freq=9, power=1.2)
    turf = _calibrate_albedo(g, target_mean=MEAN["Ground_Yard_Turf"], contrast=1.20, saturation=0.52, grime_strength=0.24, seed=84)
    soil = np.array([0.20, 0.16, 0.11], np.float32)
    k2 = np.clip((patch - 0.66) * 2.6, 0.0, 0.6)[..., None]
    _save_albedo_variant(out_dir, "Ground_Yard_Turf", _to_mean(turf * (1 - k2) + soil * k2, MEAN["Ground_Yard_Turf"]), variant_size)
    made += ["Ground_Lawn", "Ground_Yard_Turf"]

    # Sport-court acrylic: smooth tinted coating over the painted court asphalt grain
    pa, _, _ = _build_painted_asphalt(sources["asph_s"], sources["asph_sn"], sources["asph_sr"], MEAN["Surface_Court_Acrylic"],
                                      paint_opacity=0.88, wear=0.10, seed=85)
    _save_albedo_variant(out_dir, "Surface_Court_Acrylic", _to_mean(pa, MEAN["Surface_Court_Acrylic"]), variant_size)
    made.append("Surface_Court_Acrylic")

    # New natural / hardscape ground (procedural, seamless, own normal map)
    S = ground_size
    rng = np.random.default_rng(90)
    # Mulch: shredded bark chips (elongated dark/light strokes) over dark soil
    n1 = periodic_noise(S, S, seed=91, max_freq=64, power=0.6, min_freq=16)
    n2 = periodic_noise(S, S, seed=92, max_freq=8, power=1.4)
    chips = np.zeros((S, S), np.float32)
    for _ in range(900):
        y, x = rng.integers(0, S, 2)
        L, ang = rng.uniform(3, 9), rng.uniform(0, np.pi)
        for t in np.linspace(-L / 2, L / 2, 10):
            chips[int(y + t * np.sin(ang)) % S, int(x + t * np.cos(ang)) % S] = rng.uniform(0.4, 1.0)
    chips = np.asarray(Image.fromarray((chips * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7)), np.float32) / 255.0
    h_m = 0.6 * chips + 0.3 * n1 + 0.1 * n2
    base = np.array(MEAN["Ground_Dirt_Mulch"], np.float32)
    mul = base[None, None, :] * (0.40 + 1.10 * h_m[..., None]) * (0.85 + 0.30 * n2[..., None])
    _save_material(out_dir, "Ground_Dirt_Mulch", _to_mean(mul, MEAN["Ground_Dirt_Mulch"]), _height_to_normal(h_m, 3.0), np.full((S, S), 0.93, np.float32))
    # Gravel: dense small pebbles, mixed greys
    h_g, t_g = _stone_field(S, n=2600, r_lo=1.4, r_hi=3.2, seed=93, softness=0.8)
    grav = np.dstack([0.34 + 0.22 * t_g, 0.33 + 0.21 * t_g, 0.31 + 0.19 * t_g]) * (0.55 + 0.45 * h_g[..., None])
    _save_material(out_dir, "Ground_Gravel", _to_mean(grav, MEAN["Ground_Gravel"]), _height_to_normal(h_g, 2.2), np.full((S, S), 0.90, np.float32))
    # Riprap: large angular quarry stones (wrapped Voronoi cells) with dark voids between them
    h_r, t_r = _voronoi_stones(S, n=46, seed=94)
    rough = periodic_noise(S, S, seed=95, max_freq=48, power=0.8, min_freq=8)
    h_r = np.clip(h_r * (0.85 + 0.3 * rough), 0, 1.0)
    rip = np.dstack([0.30 + 0.12 * t_r, 0.29 + 0.11 * t_r, 0.27 + 0.10 * t_r]) * (0.30 + 0.80 * h_r[..., None])
    _save_material(out_dir, "Ground_Riprap_Shore", _to_mean(rip, MEAN["Ground_Riprap_Shore"]), _height_to_normal(h_r, 4.0), np.full((S, S), 0.88, np.float32))
    # Sand: fine grain + soft wind ripples
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    ripple = 0.5 + 0.5 * np.sin(2 * np.pi * (6 * xx / S + 2 * yy / S) + 2.0 * n2)
    grain = periodic_noise(S, S, seed=96, max_freq=120, power=0.3, min_freq=40)
    h_s = 0.35 * ripple + 0.65 * grain
    sand = np.array(MEAN["Ground_Sand"], np.float32)[None, None, :] * (0.88 + 0.22 * h_s[..., None])
    _save_material(out_dir, "Ground_Sand", _to_mean(sand, MEAN["Ground_Sand"]), _height_to_normal(h_s, 1.2), np.full((S, S), 0.92, np.float32))
    # Hex / modular concrete pavers (~0.30 m across on the 4 m world tile), dark sanded joints
    cols, rows = 14, 16  # pointy-top hex lattice (unit radius), periodic over the square tile (rows even)
    W, H = cols * np.sqrt(3.0), rows * 1.5
    px, py = xx / S * W, yy / S * H
    best = np.full((S, S), 1e9, np.float32)
    second = np.full((S, S), 1e9, np.float32)
    cell = np.zeros((S, S), np.float32)
    tone_rng = np.random.default_rng(97)
    for jr in range(rows):
        for ic in range(cols):
            cx, cy = (ic + (0.5 if jr % 2 else 0.0)) * np.sqrt(3.0), jr * 1.5
            dxp = (px - cx + W / 2) % W - W / 2
            dyp = (py - cy + H / 2) % H - H / 2
            d = np.sqrt(dxp * dxp + dyp * dyp)
            upd = d < best
            second = np.where(upd, best, np.minimum(second, d))
            best = np.where(upd, d, best)
            cell = np.where(upd, float(tone_rng.uniform(0.0, 1.0)), cell)
    edge = np.clip((second - best) * 6.0, 0.0, 1.0)
    h_h = np.where(edge < 0.25, edge, 0.25 + 0.75 * edge ** 0.3)
    hexa = np.array(MEAN["Ground_HexPaver"], np.float32)[None, None, :] * (0.86 + 0.20 * cell[..., None]) * (0.30 + 0.70 * np.clip(edge * 3, 0, 1)[..., None])
    hexa = hexa * (0.92 + 0.16 * n2[..., None])
    _save_material(out_dir, "Ground_HexPaver", _to_mean(hexa, MEAN["Ground_HexPaver"]), _height_to_normal(h_h, 2.0), np.full((S, S), 0.85, np.float32))
    # ADA tactile warning strip: safety-yellow polymer with a truncated-dome grid
    T = 128
    ty, tx = np.mgrid[0:T, 0:T].astype(np.float32)
    dom = np.clip(1.0 - np.hypot((tx % 4) - 1.5, (ty % 4) - 1.5) / 1.6, 0.0, 1.0)
    tac = np.array([0.56, 0.46, 0.14], np.float32)[None, None, :] * (0.86 + 0.20 * dom[..., None])
    _save_material(out_dir, "Surface_Tactile_Yellow", tac, _height_to_normal(dom, 1.5), np.full((T, T), 0.75, np.float32))
    made += ["Ground_Dirt_Mulch", "Ground_Gravel", "Ground_Riprap_Shore", "Ground_Sand", "Ground_HexPaver", "Surface_Tactile_Yellow"]
    return made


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
    rb1_alb, rb1_nrm, rb1_rgh = _load_scan_maps("red_brick", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=3)
    rb2_alb, rb2_nrm, rb2_rgh = _load_scan_maps("brick_wall_001", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=3)
    bb_alb, bb_nrm, bb_rgh = _load_scan_maps("brick_wall_04", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=3)
    tb_alb, tb_nrm, tb_rgh = _load_scan_maps("yellow_bricks", hero_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=3)
    grass_alb, grass_nrm, grass_rgh = _load_scan_maps("leafy_grass", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    tar_alb, tar_nrm, tar_rgh = _load_scan_maps("asphalt_04", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    shng_alb, shng_nrm, shng_rgh = _load_scan_maps("roof_slates_02", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    bal_alb, bal_nrm, bal_rgh = _load_scan_maps("gravel_embedded_concrete", hero_size, cache_dir=cc0_cache, local_dir=local_pbr)
    plst_alb, plst_nrm, plst_rgh = _load_scan_maps("plastered_wall", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr)
    tile_alb, tile_nrm, tile_rgh = _load_scan_maps("tiled_floor_001", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr, tile_repeat=2)
    met_alb, met_nrm, met_rgh = _load_scan_maps("rusty_metal_04", secondary_size, cache_dir=cc0_cache, local_dir=local_pbr)

    # 1. Ground_Asphalt — authentic gritty weathered NYC roadway asphalt (charcoal with aggregate)
    # Phase 3 grime calibration: darker charcoal, near-neutral, utility-cut patches + tar-snake crack seal
    g_asph_a = _calibrate_albedo(asph_alb, target_mean=(0.185, 0.188, 0.196), contrast=1.20, saturation=0.25, grime_strength=0.24, seed=11)
    g_asph_a, g_asph_r = add_asphalt_wear(g_asph_a, asph_rgh, seed=111, px_per_m=hero_size / 4.0)
    _save_material(out_pbr_dir, "Ground_Asphalt", g_asph_a, _scale_normal_strength(asph_nrm, 0.85), g_asph_r, emit_specular=True, spec_intensity=0.32, spec_size=GROUND_SPEC_SIZE)

    # 2. Ground_Parking — slightly worn lot asphalt
    g_park_a = _calibrate_albedo(asph07_alb, target_mean=(0.205, 0.208, 0.214), contrast=1.15, saturation=0.25, grime_strength=0.26, seed=12)
    _save_material(out_pbr_dir, "Ground_Parking", g_park_a, _scale_normal_strength(asph07_nrm, 0.85), asph07_rgh)

    # 3. Ground_Concrete — authentic weathered NYC grey concrete sidewalk slabs (NOT blinding white!)
    # Phase 3: stained mid-grey (was a bright warm cream ~0.44 luma) - gum spots, drip stains, soot drift
    g_conc_a = _calibrate_albedo(conc_sw_alb, target_mean=(0.375, 0.372, 0.364), contrast=1.22, saturation=0.20, grime_strength=0.28, seed=13)
    g_conc_a = add_sidewalk_stains(g_conc_a, seed=101, px_per_m=hero_size / 4.0)
    g_conc_a, g_conc_n = _add_sidewalk_joints(g_conc_a, _scale_normal_strength(conc_sw_nrm, 0.80), grid_n=2)
    _save_material(out_pbr_dir, "Ground_Concrete", g_conc_a, g_conc_n, np.clip(conc_sw_rgh * 1.05, 0.65, 0.98), emit_specular=True, spec_intensity=0.12, spec_size=GROUND_SPEC_SIZE)

    # 3B. Ground_YardPaving — residential backyard patios / driveways (Phase 5A yard lots): older, warmer,
    #     darker poured concrete than the street sidewalk, smaller slabs, dirt-filled joints, heavier staining
    g_yard_a, g_yard_n, g_yard_r = build_yard_paving(bal_alb, bal_nrm, bal_rgh, px_per_m=hero_size / 4.0)
    _save_material(out_pbr_dir, "Ground_YardPaving", g_yard_a, g_yard_n, g_yard_r, emit_specular=True, spec_intensity=0.08, spec_size=GROUND_SPEC_SIZE)

    # 4. Ground_Grass — authentic weathered NYC urban park turf (muted olive/dry-straw green, zero neon!)
    g_grass_a = _calibrate_albedo(grass_alb, target_mean=(0.175, 0.215, 0.118), contrast=1.18, saturation=0.56, grime_strength=0.24, seed=14)
    _save_material(out_pbr_dir, "Ground_Grass", g_grass_a, _scale_normal_strength(grass_nrm, 0.85), np.clip(grass_rgh, 0.80, 0.98))

    # Exterior structural surfaces get a (quarter-res, very low intensity) SpecSampler so the compiler
    # promotes them to `normal_spec_detail.sps` + `nyc_env_noise_heavy` macro grime (not plain normal_detail)
    wall_spec = {"emit_specular": True, "spec_intensity": 0.10, "spec_size": max(64, hero_size // 2)}

    # 5. WallSurface_Brick & WallSurface_Brick_Plain — weathered NYC red brick (real mortar & soot!)
    w_rb_a = _calibrate_albedo(rb1_alb, target_mean=(0.330, 0.195, 0.160), contrast=1.15, saturation=0.66, grime_strength=0.26, seed=21)
    _save_material(out_pbr_dir, "WallSurface_Brick", w_rb_a, _scale_normal_strength(rb1_nrm, 0.85), np.clip(rb1_rgh, 0.75, 0.98), **wall_spec)
    w_rbp_a = _calibrate_albedo(rb2_alb, target_mean=(0.350, 0.215, 0.175), contrast=1.12, saturation=0.62, grime_strength=0.26, seed=22)
    _save_material(out_pbr_dir, "WallSurface_Brick_Plain", w_rbp_a, _scale_normal_strength(rb2_nrm, 0.85), np.clip(rb2_rgh, 0.75, 0.98), **wall_spec)

    # 6. WallSurface_BrownBrick_Plain — classic Harlem/Bronx dark brown tenement & NYCHA brick
    w_bb_a = _calibrate_albedo(bb_alb, target_mean=(0.270, 0.205, 0.172), contrast=1.15, saturation=0.62, grime_strength=0.26, seed=23)
    _save_material(out_pbr_dir, "WallSurface_BrownBrick_Plain", w_bb_a, _scale_normal_strength(bb_nrm, 0.85), np.clip(bb_rgh, 0.78, 0.98), **wall_spec)

    # 7. WallSurface_TanBrick_Plain — iconic buff/tan NYCHA project masonry
    w_tb_a = _calibrate_albedo(tb_alb, target_mean=(0.430, 0.390, 0.320), contrast=1.10, saturation=0.58, grime_strength=0.26, seed=24)
    _save_material(out_pbr_dir, "WallSurface_TanBrick_Plain", w_tb_a, _scale_normal_strength(tb_nrm, 0.80), np.clip(tb_rgh, 0.78, 0.98), **wall_spec)

    # 8. WallSurface_Concrete & Plain — weathered NYC cast concrete / limestone trim (gritty mid-grey!)
    w_c_a = _calibrate_albedo(conc_w_alb, target_mean=(0.420, 0.415, 0.400), contrast=1.15, saturation=0.30, grime_strength=0.26, seed=25)
    _save_material(out_pbr_dir, "WallSurface_Concrete", w_c_a, _scale_normal_strength(conc_w_nrm, 0.80), np.clip(conc_w_rgh, 0.75, 0.98), **wall_spec)
    w_cp_a = _calibrate_albedo(conc_sw_alb, target_mean=(0.400, 0.396, 0.385), contrast=1.12, saturation=0.28, grime_strength=0.26, seed=26)
    _save_material(out_pbr_dir, "WallSurface_Concrete_Plain", w_cp_a, _scale_normal_strength(conc_sw_nrm, 0.75), np.clip(conc_sw_rgh, 0.75, 0.98), **wall_spec)

    # 9. WallSurface_Glass — dark reflective architectural glass with venetian blinds & mullions
    g_alb, g_nrm, g_rgh = _build_nyc_architectural_glass(hero_size)
    _save_material(out_pbr_dir, "WallSurface_Glass", g_alb, g_nrm, g_rgh, emit_specular=True, spec_intensity=0.88)

    # 9B. Painted lap siding (Phase 4 `painted_stucco` bucket: Bronx/Queens frame houses), muted overcast paints
    for sd_name, sd_mean, sd_seed in (("WallSurface_Siding_White", (0.470, 0.465, 0.445), 61),
                                      ("WallSurface_Siding_SlateBlue", (0.300, 0.340, 0.380), 62),
                                      ("WallSurface_Siding_Sage", (0.340, 0.360, 0.300), 63)):
        sd_a, sd_n, sd_r = build_lap_siding(conc_sw_alb, conc_sw_nrm, conc_sw_rgh, target_mean=sd_mean, seed=sd_seed)
        _save_material(out_pbr_dir, sd_name, sd_a, sd_n, sd_r, **wall_spec)

    # 10. Roofs & Ballast
    r_tar_a = _calibrate_albedo(tar_alb, target_mean=(0.18, 0.185, 0.19), contrast=1.18, saturation=0.25, grime_strength=0.24, seed=31)
    _save_material(out_pbr_dir, "RoofSurface_Tar", r_tar_a, _scale_normal_strength(tar_nrm, 0.85), np.clip(tar_rgh, 0.78, 0.98), **wall_spec)
    r_sh_a = _calibrate_albedo(shng_alb, target_mean=(0.21, 0.21, 0.22), contrast=1.15, saturation=0.35, grime_strength=0.16, seed=32)
    _save_material(out_pbr_dir, "RoofSurface_Shingle", r_sh_a, _scale_normal_strength(shng_nrm, 0.90), np.clip(shng_rgh, 0.72, 0.96))
    r_grn_a = _calibrate_albedo(grass_alb[::2, ::2], target_mean=(0.20, 0.27, 0.15), contrast=1.08, saturation=0.75)
    _save_material(out_pbr_dir, "RoofSurface_Green", r_grn_a, _scale_normal_strength(grass_nrm[::2, ::2], 0.70), grass_rgh[::2, ::2])
    bal_a = _calibrate_albedo(bal_alb, target_mean=(0.34, 0.32, 0.29), contrast=1.22, saturation=0.55, grime_strength=0.22, seed=33)
    _save_material(out_pbr_dir, "Surface_Rail_Ballast", bal_a, _scale_normal_strength(bal_nrm, 0.95), np.clip(bal_rgh, 0.80, 0.98))
    # Muted aluminium-coated / reflective flat roofs (Phase 4 `silver_coated_muted`: bright white roofs clamped
    # into the overcast palette so they never bloom against the dark East Coast streetscape)
    r_sil_a = _calibrate_albedo(tar_alb, target_mean=(0.40, 0.41, 0.42), contrast=0.85, saturation=0.08, grime_strength=0.30, seed=34)
    _save_material(out_pbr_dir, "RoofSurface_SilverCoat", r_sil_a, _scale_normal_strength(tar_nrm, 0.6), np.clip(tar_rgh * 0.9, 0.55, 0.9), **wall_spec)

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
    # Weathered off-white thermoplastic (crosswalk bars, stall lines): without its own texture the compiler's
    # keyword fallback bound `Road_Markings` to asphalt and the bars rendered as dark smudges.
    rm_a, rm_n, rm_r = build_road_marking_paint(asph_s, asph_sn, asph_sr)
    _save_material(out_pbr_dir, "Road_Markings", rm_a, rm_n, rm_r)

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

    # 13. Rockstar CodeWalker-parity Detail Map (`ENV_NOISE_HEAVY` equivalent), RGBA Weathering Decals, & Night Emissive Windows
    # 13A. Macro grunge detail map centered around 0.50 (used by `normal_detail.sps` & `normal_spec_detail.sps` to kill tiling!)
    c_luma = 0.299 * conc_sw_alb[..., 0] + 0.587 * conc_sw_alb[..., 1] + 0.114 * conc_sw_alb[..., 2]
    a_luma = 0.299 * tar_alb[..., 0] + 0.587 * tar_alb[..., 1] + 0.114 * tar_alb[..., 2]
    detail_raw = 0.55 * (c_luma - c_luma.mean()) + 0.45 * (a_luma - a_luma.mean())
    detail_img = np.clip(0.50 + detail_raw * 1.45, 0.12, 0.88)
    detail_rgb = np.dstack([detail_img, detail_img, detail_img])
    Image.fromarray((detail_rgb * 255).astype(np.uint8), mode="RGB").save(out_pbr_dir / "nyc_env_noise_heavy.png")

    # 13B. RGBA Curb-Gutter Grime Strip (`nyc_decal_gutter_grime.png`) — feathers dark curb dirt/leaves/oil smoothly onto asphalt
    gh, gw = 256, 512
    yy = np.linspace(0.0, 1.0, gh, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, gw, dtype=np.float32)[None, :]
    noise_g = np.asarray(
        Image.fromarray((np.clip(c_luma, 0, 1) * 255).astype(np.uint8), mode="L").resize((gw, gh), Image.Resampling.BILINEAR),
        dtype=np.float32,
    ) / 255.0
    # Dense dark grime along curb edge (y=0..0.35), organic feathered fade to transparent by y=1.0
    edge_fade = np.clip(1.0 - np.power(yy, 0.72), 0.0, 1.0)
    blotch = np.clip(0.55 + 0.65 * (noise_g - 0.35) + 0.18 * np.sin(xx * 6.0 * np.pi), 0.0, 1.0)
    alpha_g = np.clip(edge_fade * blotch * 0.82, 0.0, 0.86)
    col_g = np.dstack([
        np.full((gh, gw), 0.075, dtype=np.float32) + 0.04 * noise_g,
        np.full((gh, gw), 0.072, dtype=np.float32) + 0.038 * noise_g,
        np.full((gh, gw), 0.068, dtype=np.float32) + 0.032 * noise_g,
        alpha_g,
    ])
    Image.fromarray((np.clip(col_g, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_gutter_grime.png")

    # 13C. RGBA Oil Splats & Cracked Tar Patches (`nyc_decal_oil_splats.png`) — Rockstar `DC_Parking_Splats_01` equivalent
    oh, ow = 256, 256
    oy, ox = np.mgrid[0:oh, 0:ow].astype(np.float32) / float(oh) - 0.5
    rad = np.sqrt(ox * ox * 1.4 + oy * oy * 1.1)
    oil_n = np.asarray(
        Image.fromarray((np.clip(a_luma, 0, 1) * 255).astype(np.uint8), mode="L").resize((ow, oh), Image.Resampling.BILINEAR),
        dtype=np.float32,
    ) / 255.0
    mask_o = np.clip((0.44 - rad) * 3.4, 0.0, 1.0) * np.clip(0.45 + 0.9 * (1.0 - oil_n), 0.0, 1.0)
    col_o = np.dstack([
        np.full((oh, ow), 0.055, dtype=np.float32),
        np.full((oh, ow), 0.055, dtype=np.float32),
        np.full((oh, ow), 0.058, dtype=np.float32),
        np.clip(mask_o * 0.72, 0.0, 0.78),
    ])
    Image.fromarray((np.clip(col_o, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_oil_splats.png")

    # 13D. RGBA Wall-Base Soot & Rain Streaks (`nyc_decal_wall_grime.png`) — Rockstar `IM_WallOverlay01` equivalent
    wh, ww = 256, 256
    wy = np.linspace(0.0, 1.0, wh, dtype=np.float32)[:, None]  # 0=top of decal, 1=bottom at sidewalk
    wx = np.linspace(0.0, 1.0, ww, dtype=np.float32)[None, :]
    rng_w = np.random.default_rng(77)
    streak_cols = rng_w.uniform(0.25, 1.0, (1, 32)).astype(np.float32)
    streak_map = np.asarray(
        Image.fromarray((streak_cols * 255).astype(np.uint8), mode="L").resize((ww, wh), Image.Resampling.BICUBIC),
        dtype=np.float32,
    ) / 255.0
    # Dark splashback at bottom (wy -> 1) + subtle vertical rain drips from top
    base_splash = np.power(wy, 2.2) * 0.76
    top_drips = np.power(1.0 - wy, 3.0) * streak_map * 0.35
    alpha_w = np.clip((base_splash + top_drips) * (0.65 + 0.45 * oil_n), 0.0, 0.75)
    col_w = np.dstack([
        np.full((wh, ww), 0.085, dtype=np.float32),
        np.full((wh, ww), 0.080, dtype=np.float32),
        np.full((wh, ww), 0.072, dtype=np.float32),
        alpha_w,
    ])
    Image.fromarray((np.clip(col_w, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_wall_grime.png")

    # 13E. Warm Night Emissive Apartment Window Atlas (`nyc_window_emissive_night.png`) for `emissivenight.sps`
    eh, ew = 256, 256
    em_img = Image.new("RGB", (ew, eh), (12, 10, 8))
    em_draw = ImageDraw.Draw(em_img)
    rng_e = np.random.default_rng(99)
    pw, ph = ew // 2, eh // 2
    fw = 5
    palettes = [(255, 206, 132), (248, 224, 178), (218, 228, 245), (255, 186, 105)]
    for gy in range(2):
        for gx in range(2):
            c_rgb = palettes[(gy * 2 + gx) % len(palettes)]
            x0, y0 = gx * pw + fw, gy * ph + fw
            x1, y1 = (gx + 1) * pw - fw, (gy + 1) * ph - fw
            pane = np.zeros((y1 - y0, x1 - x0, 3), dtype=np.float32)
            yy_e = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)[:, None]
            # Warm ceiling lamp glow brighter near upper-middle, curtains darker on edges
            glow = 0.55 + 0.45 * np.sin(np.clip(yy_e * 1.15, 0.0, 1.0) * np.pi)
            pane[:] = np.asarray(c_rgb, dtype=np.float32)[None, None, :] * glow[..., None]
            # Venetian blinds across top 35%
            bh_e = int((y1 - y0) * float(rng_e.uniform(0.25, 0.48)))
            if bh_e > 4:
                slats = 0.48 + 0.25 * np.sin(np.arange(bh_e, dtype=np.float32) * 1.1)[:, None, None]
                pane[:bh_e] *= slats
            cw_e = max(4, (x1 - x0) // 8)
            pane[:, :cw_e] *= 0.35
            pane[:, -cw_e:] *= 0.35
            em_img.paste(Image.fromarray(np.clip(pane, 0, 255).astype(np.uint8), mode="RGB"), (x0, y0))
            em_draw.rectangle([gx * pw, gy * ph, (gx + 1) * pw - 1, (gy + 1) * ph - 1], outline=(16, 14, 12), width=fw)
            mid_y = (y0 + y1) // 2
            em_draw.rectangle([x0, mid_y - 2, x1, mid_y + 2], fill=(16, 14, 12))
    em_img.save(out_pbr_dir / "nyc_window_emissive_night.png")

    # 13F. RGBA Weathered NYC Double-Yellow Centerline (`nyc_decal_double_yellow.png`)
    dh, dw = 256, 256
    dy = np.linspace(0.0, 1.0, dh, dtype=np.float32)[:, None]
    wear_n = np.asarray(
        Image.fromarray((np.clip(a_luma, 0, 1) * 255).astype(np.uint8), mode="L").resize((dw, dh), Image.Resampling.BILINEAR),
        dtype=np.float32,
    ) / 255.0
    # Two parallel 11 cm yellow stripes separated by a 10 cm asphalt gap (centered around y=0.5)
    stripe1 = np.clip((0.095 - np.abs(dy - 0.35)) * 45.0, 0.0, 1.0)
    stripe2 = np.clip((0.095 - np.abs(dy - 0.65)) * 45.0, 0.0, 1.0)
    mask_dy = np.clip((stripe1 + stripe2) * np.clip(0.58 + 0.55 * wear_n, 0.18, 0.92), 0.0, 0.92)
    col_dy = np.dstack([
        np.full((dh, dw), 0.76, dtype=np.float32) * (0.85 + 0.25 * wear_n),
        np.full((dh, dw), 0.56, dtype=np.float32) * (0.85 + 0.25 * wear_n),
        np.full((dh, dw), 0.13, dtype=np.float32) * (0.85 + 0.25 * wear_n),
        mask_dy,
    ])
    Image.fromarray((np.clip(col_dy, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_double_yellow.png")

    # 13G. RGBA Weathered NYC White Crosswalk Bar (`nyc_decal_crosswalk.png`)
    ch, cw = 256, 256
    cy = np.linspace(0.0, 1.0, ch, dtype=np.float32)[:, None]
    cx = np.linspace(0.0, 1.0, cw, dtype=np.float32)[None, :]
    edge_x = np.clip(np.minimum(cx, 1.0 - cx) * 28.0, 0.0, 1.0)
    edge_y = np.clip(np.minimum(cy, 1.0 - cy) * 28.0, 0.0, 1.0)
    tire_scuff = 0.62 + 0.38 * np.abs(np.sin(cx * 3.0 * np.pi))
    mask_cw = np.clip(edge_x * edge_y * tire_scuff * np.clip(0.55 + 0.55 * wear_n, 0.20, 0.88), 0.0, 0.86)
    col_cw = np.dstack([
        np.full((ch, cw), 0.76, dtype=np.float32) * (0.88 + 0.18 * wear_n),
        np.full((ch, cw), 0.75, dtype=np.float32) * (0.88 + 0.18 * wear_n),
        np.full((ch, cw), 0.72, dtype=np.float32) * (0.88 + 0.18 * wear_n),
        mask_cw,
    ])
    Image.fromarray((np.clip(col_cw, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_crosswalk.png")

    # 13H. RGBA Cast-Iron NYC Manhole Cover (`nyc_decal_manhole.png`)
    mh, mw = 256, 256
    my, mx = np.mgrid[0:mh, 0:mw].astype(np.float32) / float(mh) - 0.5
    mr = np.sqrt(mx * mx + my * my)
    ang = np.arctan2(my, mx)
    # Dark asphalt repair ring (r=0.40..0.48), iron rim (r=0.35..0.40), cast-iron waffle lid (r<0.35)
    lid = np.clip((0.36 - mr) * 40.0, 0.0, 1.0)
    collar = np.clip((0.47 - mr) * 16.0, 0.0, 1.0) * (1.0 - lid)
    waffle = 0.82 + 0.18 * (np.sin(mr * 95.0) * 0.5 + np.sin(ang * 12.0) * 0.5)
    ring_groove = np.where((mr > 0.31) & (mr < 0.355), 0.45, 1.0)
    iron_r = (0.20 * lid * waffle * ring_groove + 0.09 * collar) * (0.85 + 0.25 * wear_n)
    iron_g = (0.19 * lid * waffle * ring_groove + 0.09 * collar) * (0.85 + 0.25 * wear_n)
    iron_b = (0.18 * lid * waffle * ring_groove + 0.095 * collar) * (0.85 + 0.25 * wear_n)
    alpha_m = np.clip(lid * 0.96 + collar * 0.58, 0.0, 0.96)
    col_m = np.dstack([iron_r, iron_g, iron_b, alpha_m])
    Image.fromarray((np.clip(col_m, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_manhole.png")

    # 13I. RGBA Cast-Iron NYC Curb Storm-Drain Grate (`nyc_decal_storm_grate.png`)
    sh_g, sw_g = 256, 256
    sy = np.linspace(0.0, 1.0, sh_g, dtype=np.float32)[:, None]
    sx = np.linspace(0.0, 1.0, sw_g, dtype=np.float32)[None, :]
    in_frame = ((sx > 0.08) & (sx < 0.92) & (sy > 0.10) & (sy < 0.90)).astype(np.float32)
    in_inner = ((sx > 0.16) & (sx < 0.84) & (sy > 0.18) & (sy < 0.82)).astype(np.float32)
    bars = ((np.sin(sx * 10.0 * 2.0 * np.pi) > 0.0) | (np.abs(sy - 0.5) < 0.055)).astype(np.float32)
    slot_dark = in_inner * (1.0 - bars)
    grate_metal = in_frame * (1.0 - slot_dark)
    grime_skirt = np.clip(1.0 - np.maximum(np.abs(sx - 0.5), np.abs(sy - 0.5)) * 2.0, 0.0, 1.0) * 0.55
    gr_r = 0.18 * grate_metal + 0.025 * slot_dark + 0.06 * grime_skirt * (1.0 - in_frame)
    gr_g = 0.17 * grate_metal + 0.025 * slot_dark + 0.058 * grime_skirt * (1.0 - in_frame)
    gr_b = 0.16 * grate_metal + 0.028 * slot_dark + 0.055 * grime_skirt * (1.0 - in_frame)
    alpha_s = np.clip(in_frame * 0.95 + grime_skirt * (1.0 - in_frame), 0.0, 0.96)
    col_s = np.dstack([gr_r, gr_g, gr_b, alpha_s])
    Image.fromarray((np.clip(col_s, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_storm_grate.png")

    # 13J. RGBA lane tire tracks (`nyc_decal_tire_lanes.png`): polished wheel paths + centre oil drips
    tl = build_tire_lane_decal(256, 512, seed=121)
    Image.fromarray((np.clip(tl, 0, 1) * 255).astype(np.uint8), mode="RGBA").save(out_pbr_dir / "nyc_decal_tire_lanes.png")

    # 14. NYC Ground & Material Grammar (src/gis/ground_grammar.py): facade / roof families as albedo-only
    #     variants that share their parent's normal + spec maps, and the new natural / hardscape ground
    build_grammar_materials(
        out_pbr_dir,
        sources={"conc_sw": conc_sw_alb, "conc_w": conc_w_alb, "tar": tar_alb, "shingle": shng_alb, "grass": grass_alb,
                 "asph_s": g_asph_a[::2, ::2], "asph_sn": asph_nrm[::2, ::2], "asph_sr": asph_rgh[::2, ::2],
                 "conc_sw_nrm": conc_sw_nrm, "conc_sw_rgh": conc_sw_rgh},
        variant_size=VARIANT_SIZE,
    )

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
