"""Layer 2 procedural Clean-IP PBR material library.

Generates seamless, tileable ``size x size`` PBR maps (albedo, OpenGL
tangent-space normal, ORM = occlusion/roughness/metallic) for every material in
``glb_exporter.MATERIAL_ORDER`` using only NumPy + Pillow. Every pixel is
synthesised from code, so the output is 100% commercially owned.

One texture tile covers ``UV_TILE_METRES`` (4 m) of world space, matching the
UV scaling of the glb exporter. Regional palettes vary the colour tones so each
city profile can pick a distinct facade look.
"""
from __future__ import annotations

import hashlib
import json
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .glb_exporter import MATERIAL_ORDER

DEFAULT_PALETTE = "northeast_brick_limestone_glass"
DEFAULT_OUT_ROOT = Path(r"D:\nyc-map-build\master_ir\textures")

# Colours are sRGB 0-255 triples.
PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "northeast_brick_limestone_glass": {
        "brick": (142, 68, 54),
        "mortar": (176, 170, 160),
        "stone": (190, 184, 170),
        "glass": (86, 128, 150),
        "spandrel": (52, 66, 74),
        "mullion": (150, 156, 160),
        "tar": (46, 48, 50),
        "asphalt": (38, 38, 40),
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
    },
    "midwest_masonry": {
        "brick": (122, 78, 58),
        "mortar": (150, 146, 138),
        "stone": (150, 148, 140),
        "glass": (110, 134, 128),
        "spandrel": (58, 62, 60),
        "mullion": (112, 118, 118),
        "tar": (40, 42, 42),
        "asphalt": (34, 34, 36),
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
    """Two-bay window layout inside one 4 m tile (512-px reference space)."""
    cell = 512.0 / cols
    xc = np.mod(x, cell)
    glass = (xc >= 64) & (xc < cell - 64) & (y >= 150) & (y < 360)
    frame = (xc >= 56) & (xc < cell - 56) & (y >= 142) & (y < 368) & ~glass
    sill = (xc >= 48) & (xc < cell - 48) & (y >= 368) & (y < 384)
    lit = (np.floor(x / cell).astype(int) % 2) == 1  # every second bay is lit
    return {"glass": glass, "frame": frame, "sill": sill, "lit": lit}


# --------------------------------------------------------------------------- materials
def _mat_brick(p: dict, rng: np.random.Generator, size: int) -> dict[str, np.ndarray]:
    y, x = _grid(size)
    row = np.floor(np.mod(y + 7, 512) / 16).astype(int) % 32
    off = np.where(row % 2 == 1, 32, 0)
    xs = np.mod(x + 5 + off, 512)
    ym = np.mod(y + 7, 16)
    xm = np.mod(xs, 64)
    mortar = (ym < 2) | (xm < 2)
    tint = rng.random((32, 8))
    bi = (np.floor(xs / 64).astype(int)) % 8
    t = tint[row, bi]
    grain = _fbm(rng, size, 16, 3)
    brick = _rgb(p["brick"])[None, None, :] * (0.78 + 0.34 * t[..., None]) * (0.9 + 0.2 * grain[..., None])
    albedo = np.where(mortar[..., None], _rgb(p["mortar"])[None, None, :] * (0.9 + 0.2 * grain[..., None]), brick)
    height = np.where(mortar, 0.0, 0.7 + 0.2 * grain)
    ao = np.where(mortar, 0.55, 1.0)
    rough = np.where(mortar, 0.95, 0.85)
    metal = np.zeros((size, size))

    w = _window_masks(y, x)
    stone = _rgb(p["stone"])[None, None, :]
    lit_col = np.array([0.95, 0.80, 0.50])
    dark_col = _rgb(p["spandrel"]) * 0.55
    pane = np.where(w["lit"][..., None], lit_col[None, None, :] * (0.8 + 0.3 * grain[..., None]),
                    dark_col[None, None, :] * (0.8 + 0.5 * grain[..., None]))
    for mask, col, hgt in ((w["frame"], stone, 0.8), (w["sill"], stone * 0.95, 0.95)):
        albedo = np.where(mask[..., None], col, albedo)
        height = np.where(mask, hgt, height)
        ao = np.where(mask, 1.0, ao)
        rough = np.where(mask, 0.8, rough)
    albedo = np.where(w["glass"][..., None], pane, albedo)
    height = np.where(w["glass"], 0.15, height)
    ao = np.where(w["glass"], 0.7, ao)
    rough = np.where(w["glass"], 0.15, rough)
    return _pack(albedo, height, ao, rough, metal, 5.0)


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
    albedo = np.where(w["frame"][..., None], block * 0.55, albedo)
    pane = _rgb(p["glass"])[None, None, :] * 0.45 * (0.8 + 0.4 * grain[..., None])
    albedo = np.where(w["glass"][..., None], pane, albedo)
    height = np.where(w["frame"], 0.1, height)
    height = np.where(w["glass"], 0.25, height)
    height = np.where(w["sill"], 0.9, height)
    albedo = np.where(w["sill"][..., None], block * 1.05, albedo)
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
    y, x = _grid(size)
    grain = _pnoise(rng, size, 256)
    mid = _fbm(rng, size, 6, 5)
    agg = (_pnoise(rng, size, 170) > 0.86).astype(np.float64)  # light aggregate chips
    base = _rgb(p["asphalt"])[None, None, :]
    albedo = base * (0.8 + 0.4 * grain[..., None]) * (0.85 + 0.3 * mid[..., None])
    albedo = albedo + agg[..., None] * 0.10
    # faded crosswalk bars + worn curb-edge strip
    bars = (y >= 180) & (y < 332) & (np.mod(x + 16, 64) < 32)
    wear = _pnoise(rng, size, 64)
    cross = bars * (0.10 + 0.10 * wear)
    albedo = albedo + cross[..., None]
    curb = (x >= 440) & (x < 472)
    albedo = np.where(curb[..., None], albedo * 0.82, albedo)
    height = 0.55 * grain + 0.25 * mid + 0.15 * agg - np.where(curb, 0.12, 0.0)
    ao = 0.85 + 0.15 * grain
    rough = np.clip(0.88 - 0.12 * agg + 0.05 * cross, 0.0, 1.0)
    return _pack(albedo, height, ao, rough, np.zeros((size, size)), 3.0)


_BUILDERS: dict[str, Callable[[dict, np.random.Generator, int], dict[str, np.ndarray]]] = {
    "WallSurface_Brick": _mat_brick,
    "WallSurface_Glass": _mat_glass,
    "WallSurface_Concrete": _mat_concrete,
    "RoofSurface_Tar": _mat_tar,
    "Ground_Asphalt": _mat_asphalt,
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

    materials: dict[str, dict[str, Any]] = {}
    for mat in MATERIAL_ORDER:
        maps = _BUILDERS[mat](colours, _rng(palette_name, mat), size)
        entry: dict[str, Any] = {"sha256": {}}
        for kind in ("albedo", "normal", "orm"):
            fname = f"{mat}_{kind}.png"
            Image.fromarray(maps[kind], "RGB").save(out / fname, optimize=True)
            entry[kind] = fname
            entry["sha256"][kind] = _sha256(out / fname)
        materials[mat] = entry

    manifest = {
        "schema_version": 1,
        "palette": palette_name,
        "size": size,
        "uv_tile_metres": 4.0,
        "normal_convention": "opengl_tangent_space",
        "orm_channels": ["occlusion", "roughness", "metallic"],
        "license": "procedurally generated, commercially owned",
        "materials": materials,
    }
    manifest_path = out / "palette_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {**manifest, "out_dir": str(out), "manifest_path": str(manifest_path)}


if __name__ == "__main__":
    res = generate_pbr_palette()
    print(f"wrote {len(res['materials']) * 3} maps to {res['out_dir']}")
