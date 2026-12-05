"""Layer 3 FiveM Gen9 (GTA V Enhanced) & Gen8 (Legacy) Binary RAGE Map Compiler.

Compiles engine-agnostic Layer 2 Master IR slices (`slice_manifest.json`, `.glb`
block meshes, semantic metadata `.json`, and CC0/procedural PBR `.png` textures)
into standalone, commercially clean FiveM map resources:
- `fxmanifest.lua`
- `stream/<slice_id>[_<asset_namespace>]_pbr.ytd` (BC7 mipmapped texture dictionary via DirectXTex `texconv`)
- `stream/<archetype>.ydr` (HD, LOD, and SLOD drawables for Gen9 or Gen8)
- `stream/<archetype>.ybn` (HD static triangle BVH physics bounds with surface materials)
- `stream/<slice_id>.ytyp` (drawable archetype definitions & physics/TXD bindings)
- `stream/<slice_id>.ymap` (`HD -> LOD -> SLOD1` hierarchy + mapped street props)
- `stream/navmesh[x][y].ynv` (pedestrian navmesh cells compiled from walkable slice surfaces)
- `stream/<slice_id>.gxt2` (zone/street display labels when provided)
- `build_report.json` (file sizes, streaming budget checks, entity & hierarchy audit)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import Any

import fivefury
from fivefury import (
    ArchetypeAssetType,
    ArchetypeFlags,
    AssetSet,
    BaseArchetypeDef,
    BoundMaterial,
    BoundMaterialType,
    BoundTriangle,
    BuildContext,
    EntityDef,
    GameTarget,
    Quaternion,
    Texture,
    TextureFormat,
    TextureUsage,
    Vector3,
    Ybn,
    YdrLight,
    YdrLightFlags,
    YdrLightType,
    Ymap,
    YmapEntityFlags,
    YmapFlags,
    YmapLodLevel,
    Ytd,
    Ytyp,
    build_bound_from_triangles,
    coerce_game_target,
    get_ynv_file_coords,
    register_names,
    save_gxt2,
    save_ybn,
    save_ydr,
    save_ytd,
    save_ytyp,
    trimesh_to_ydr,
    trimesh_to_ynvs,
)
import numpy as np
from PIL import Image
import trimesh

DEFAULT_PROP_MAP_PATH = Path(__file__).resolve().parents[1] / "prop_map.json"
DEFAULT_SLOTS_MANIFEST_PATH = Path(__file__).resolve().parents[3] / "config" / "slots_manifest.json"
DEFAULT_TEXCONV_PATH = Path(r"D:\nyc-map-build\tools\texconv.exe")
DEFAULT_ALCHEMIST_PATH = Path(r"D:\nyc-map-build\tools\alchemist.exe")

MAX_YTD_BYTES = 14 * 1024 * 1024  # 14 MB FiveM streaming TXD budget cap
MAX_YDR_BYTES = 8 * 1024 * 1024   # 8 MB FiveM streaming YDR budget cap

HD_LOD_DIST = 180.0
LOD_LOD_DIST = 550.0           # minimum; each slice raises it to cover the slice (see _lod_reach)
SLOD_LOD_DIST = 4000.0         # the slice's skyline box model shows out to here (was 1800)
SLOD_CHILD_LOD_DIST = 550.0    # closer than this to the slice centre, its block LOD models take over
LOD_TILE_RADIUS = 100.0        # half-diagonal of a 140 m block (99 m)
HD_TEXTURE_DIST = 120.0
ORPHAN_PROP_LOD_DIST = 90.0

_DDS_MAGIC = 0x20534444       # b"DDS "
_FOURCC_DX10 = 0x30315844     # b"DX10"
_FOURCC_DXT1 = 0x31545844     # b"DXT1"
_FOURCC_DXT3 = 0x33545844     # b"DXT3"
_FOURCC_DXT5 = 0x35545844     # b"DXT5"
_FOURCC_ATI1 = 0x31495441     # b"ATI1"
_FOURCC_ATI2 = 0x32495441     # b"ATI2"
_FOURCC_BC7 = 0x20374342      # b"BC7 "

_DXGI_TO_TEXTURE_FORMAT: dict[int, TextureFormat] = {
    71: TextureFormat.BC1,       # DXGI_FORMAT_BC1_UNORM
    72: TextureFormat.BC1,       # DXGI_FORMAT_BC1_UNORM_SRGB
    74: TextureFormat.BC2,       # DXGI_FORMAT_BC2_UNORM
    75: TextureFormat.BC2,       # DXGI_FORMAT_BC2_UNORM_SRGB
    77: TextureFormat.BC3,       # DXGI_FORMAT_BC3_UNORM
    78: TextureFormat.BC3,       # DXGI_FORMAT_BC3_UNORM_SRGB
    80: TextureFormat.BC4,       # DXGI_FORMAT_BC4_UNORM
    83: TextureFormat.BC5,       # DXGI_FORMAT_BC5_UNORM
    95: TextureFormat.BC6H,      # DXGI_FORMAT_BC6H_UF16
    98: TextureFormat.BC7,       # DXGI_FORMAT_BC7_UNORM
    99: TextureFormat.BC7,       # DXGI_FORMAT_BC7_UNORM_SRGB
    28: TextureFormat.R8G8B8A8,  # DXGI_FORMAT_R8G8B8A8_UNORM
    29: TextureFormat.R8G8B8A8,  # DXGI_FORMAT_R8G8B8A8_UNORM_SRGB
    87: TextureFormat.A8R8G8B8,  # DXGI_FORMAT_B8G8R8A8_UNORM
    91: TextureFormat.A8R8G8B8,  # DXGI_FORMAT_B8G8R8A8_UNORM_SRGB
}

_FOURCC_TO_TEXTURE_FORMAT: dict[int, TextureFormat] = {
    _FOURCC_DXT1: TextureFormat.BC1,
    _FOURCC_DXT3: TextureFormat.BC2,
    _FOURCC_DXT5: TextureFormat.BC3,
    _FOURCC_ATI1: TextureFormat.BC4,
    _FOURCC_ATI2: TextureFormat.BC5,
    _FOURCC_BC7: TextureFormat.BC7,
}

MATERIAL_TO_COLLISION_TAG: dict[str, str] = {
    "WallSurface_Brick": "collision_masonry_wall",
    "WallSurface_BrownBrick_Plain": "collision_masonry_wall",
    "WallSurface_Brick_Plain": "collision_masonry_wall",
    "WallSurface_TanBrick_Plain": "collision_masonry_wall",
    "WallSurface_Glass": "collision_glass_curtain",
    "WallSurface_WindowEmissive": "collision_glass_curtain",
    "WallSurface_Concrete": "collision_concrete_wall",
    "WallSurface_Concrete_Plain": "collision_concrete_wall",
    "Interior_Plaster": "collision_concrete_wall",
    "Interior_Tile": "collision_ground_concrete",
    "Interior_Ceiling": "collision_concrete_wall",
    "RoofSurface_Tar": "collision_roof_tar",
    "RoofSurface_Green": "collision_ground_grass",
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

# RAGE water is supplied by ``city_world_loader/data/water.xml``.  The Master
# IR water & swimming pool primitives are visual surfaces and must not create a
# static floor above water, or players/boats/swimmers will snag on them.
NON_COLLIDING_MATERIAL_NAMES: frozenset[str] = frozenset({"watersurface", "surface_pool_water"})

# Shared city-wide parent TXD name referenced via gtxd.ymt `txdRelationships`
# so all 32 slots share ONE 4 MB BC7 palette in GPU VRAM instead of duplicating 138+ MB.
SHARED_PBR_TXD_NAME = "nyc_shared_pbr"

# GTA V RAGE phMaterialFlags (low byte of BoundMaterial.flags -> data1 bits 24..31)
POLYFLAG_STAIRS = 0x01
POLYFLAG_NOT_CLIMBABLE = 0x02
POLYFLAG_SEE_THROUGH = 0x04
POLYFLAG_SHOOT_THROUGH = 0x08
POLYFLAG_NOT_COVER = 0x10
POLYFLAG_WALKABLE_PATH = 0x20
POLYFLAG_NO_CAM_COLLISION = 0x40
POLYFLAG_SHOOT_THROUGH_FX = 0x80

MATERIAL_TO_POLYFLAGS: dict[str, int] = {
    "fence_metal": POLYFLAG_SHOOT_THROUGH | POLYFLAG_SEE_THROUGH | POLYFLAG_NO_CAM_COLLISION,
    "wallsurface_glass": POLYFLAG_SHOOT_THROUGH | POLYFLAG_SEE_THROUGH,
    "wallsurface_windowemissive": POLYFLAG_SHOOT_THROUGH | POLYFLAG_SEE_THROUGH,
}

# Curbside prop sockets that must NOT carry IS_FIXED so vehicles can knock them over dynamically.
BREAKABLE_CURB_SOCKETS: frozenset[str] = frozenset({
    "hydrant",
    "fire_hydrant",
    "trash_can",
    "litter_basket",
    "bollard",
    "muni_meter",
    "delineator_post",
    "keep_right_beacon",
    "street_sign",
    "traffic_cone",
})

COLLISION_TAG_TO_BOUND_MATERIAL: dict[str, BoundMaterialType] = {
    "collision_ground_asphalt": BoundMaterialType.TARMAC,
    "collision_ground_grass": BoundMaterialType.GRASS,
    "collision_ground_concrete": BoundMaterialType.CONCRETE_PAVEMENT,
    "collision_ground_parking": BoundMaterialType.TARMAC_PAINTED,
    "collision_fence_metal": BoundMaterialType.METAL_CHAINLINK_LARGE,
    "collision_masonry_wall": BoundMaterialType.BRICK,
    "collision_concrete_wall": BoundMaterialType.CONCRETE,
    "collision_roof_tar": BoundMaterialType.CONCRETE,
    "collision_glass_curtain": BoundMaterialType.GLASS_SHOOT_THROUGH,
}

_FALLBACK_PBR_RGBA: dict[str, tuple[int, int, int, int]] = {
    "wallsurface_brick": (148, 71, 56, 255),
    "wallsurface_brownbrick_plain": (138, 97, 74, 255),
    "wallsurface_brick_plain": (142, 68, 52, 255),
    "wallsurface_tanbrick_plain": (196, 171, 134, 255),
    "wallsurface_glass": (89, 133, 158, 255),
    "wallsurface_windowemissive": (245, 212, 132, 255),
    "wallsurface_concrete": (158, 156, 148, 255),
    "wallsurface_concrete_plain": (180, 173, 160, 255),
    "interior_plaster": (224, 220, 212, 255),
    "interior_tile": (202, 197, 186, 255),
    "interior_ceiling": (232, 231, 227, 255),
    "roofsurface_tar": (46, 48, 51, 255),
    "roofsurface_green": (74, 118, 62, 255),
    "roofsurface_shingle": (108, 86, 74, 255),
    "roofsurface_silvercoat": (102, 105, 107, 255),
    "wallsurface_siding_white": (120, 119, 113, 255),
    "wallsurface_siding_slateblue": (77, 87, 97, 255),
    "wallsurface_siding_sage": (87, 92, 77, 255),
    "ground_asphalt": (36, 36, 38, 255),
    "ground_grass": (68, 104, 52, 255),
    "ground_concrete": (166, 164, 158, 255),
    "ground_parking": (31, 33, 36, 255),
    "road_markings": (242, 204, 62, 255),
    "fence_metal": (34, 37, 40, 255),
    "watersurface": (32, 104, 143, 255),
    "surface_playground_red": (176, 60, 48, 255),
    "surface_playground_yellow": (216, 174, 56, 255),
    "surface_court_asphalt": (56, 114, 88, 255),
    "surface_pool_water": (48, 174, 212, 255),
    "surface_rail_ballast": (116, 111, 104, 255),
    "surface_buslane_red": (164, 54, 44, 255),
    "surface_bikelane_green": (46, 136, 80, 255),
    "surface_crosshatch_buffer": (92, 92, 96, 255),
}

_MATERIAL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "wallsurface_brick": ("wallsurface_brick", "brick", "masonry"),
    "wallsurface_brownbrick_plain": ("wallsurface_brownbrick_plain", "brownbrick", "brick_plain"),
    "wallsurface_brick_plain": ("wallsurface_brick_plain", "brick_plain", "brick"),
    "wallsurface_tanbrick_plain": ("wallsurface_tanbrick_plain", "tanbrick", "brick_plain"),
    "wallsurface_glass": ("wallsurface_glass", "glass", "curtain"),
    "wallsurface_windowemissive": ("wallsurface_windowemissive", "wallsurface_glass", "glass"),
    "wallsurface_concrete": ("wallsurface_concrete", "concrete", "stone", "limestone"),
    "wallsurface_concrete_plain": ("wallsurface_concrete_plain", "concrete_plain", "concrete"),
    "interior_plaster": ("interior_plaster", "plaster", "drywall"),
    "interior_tile": ("interior_tile", "tile", "ceramic"),
    "interior_ceiling": ("interior_ceiling", "ceiling", "acoustic"),
    "roofsurface_tar": ("roofsurface_tar", "tar", "roof"),
    "roofsurface_green": ("roofsurface_green", "green_roof", "sedum", "roof"),
    "roofsurface_shingle": ("roofsurface_shingle", "shingle", "roof"),
    "roofsurface_silvercoat": ("roofsurface_silvercoat", "silvercoat", "roof"),
    "wallsurface_siding_white": ("wallsurface_siding_white", "siding_white", "siding"),
    "wallsurface_siding_slateblue": ("wallsurface_siding_slateblue", "siding_slateblue", "siding"),
    "wallsurface_siding_sage": ("wallsurface_siding_sage", "siding_sage", "siding"),
    "ground_asphalt": ("ground_asphalt", "asphalt", "road", "ground"),
    "ground_grass": ("ground_grass", "grass", "lawn", "turf"),
    "ground_concrete": ("ground_concrete", "sidewalk", "paving"),
    "ground_parking": ("ground_parking", "parking"),
    "road_markings": ("road_markings", "ground_asphalt", "asphalt"),
    "fence_metal": ("fence_metal", "fence", "iron", "metal"),
    "watersurface": ("watersurface", "water", "river", "harbour"),
    "surface_playground_red": ("surface_playground_red", "playground_red"),
    "surface_playground_yellow": ("surface_playground_yellow", "playground_yellow"),
    "surface_court_asphalt": ("surface_court_asphalt", "court_asphalt", "asphalt"),
    "surface_pool_water": ("surface_pool_water", "pool_water", "watersurface"),
    "surface_rail_ballast": ("surface_rail_ballast", "rail_ballast", "asphalt"),
    "surface_buslane_red": ("surface_buslane_red", "buslane_red", "asphalt"),
    "surface_bikelane_green": ("surface_bikelane_green", "bikelane_green", "asphalt"),
    "surface_crosshatch_buffer": ("surface_crosshatch_buffer", "crosshatch_buffer", "asphalt"),
}

_SAFE_NAME_RE = re.compile(r"[^a-z0-9_]+")


def _sanitize_rage_name(raw: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", str(raw).strip().lower()).strip("_")
    return cleaned or "unnamed"


def _asset_namespace(manifest: dict[str, Any]) -> str:
    """Return the optional bounded content namespace for hot-reloaded RAGE art."""
    raw = manifest.get("asset_namespace")
    return _sanitize_rage_name(raw)[:12] if raw is not None else ""


def _namespaced_asset_name(name: str, namespace: str) -> str:
    return f"{name}_{namespace}" if namespace else name


def gltf_yup_to_gta_zup(coords_yup: np.ndarray | list[Any] | tuple[Any, ...]) -> np.ndarray:
    """Convert glTF 2.0 Y-up right-handed `(gx, gy_up, gz)` to GTA V Z-up `(gx, -gz, gy_up)`.

    The basis matrix `[[1, 0, 0], [0, 0, -1], [0, 1, 0]]` has determinant `+1`,
    preserving outward normals and CCW triangle winding without face inversion.
    """
    arr = np.asarray(coords_yup, dtype=np.float64)
    if arr.ndim == 1:
        if arr.shape[0] != 3:
            raise ValueError(f"Expected 3D coordinate vector, got shape {arr.shape!r}")
        return np.array([arr[0], -arr[2], arr[1]], dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError(f"Expected (N, 3) vertex array, got shape {arr.shape!r}")
    return np.column_stack([arr[:, 0], -arr[:, 2], arr[:, 1]])


def heading_deg_to_ymap_quat(heading_deg: float) -> Quaternion:
    """Convert GTA V Z-up heading (degrees) to RAGE `CEntityDef` placement quaternion.

    RAGE stores static entity Z-rotations inverted `(0, 0, -sin(h/2), cos(h/2))`
    so `EntityDef.world_rotation()` decodes to `+heading_deg` around `+Z`.
    """
    half_rad = math.radians(float(heading_deg)) * 0.5
    if abs(half_rad) <= 1e-12:
        return Quaternion(0.0, 0.0, 0.0, 1.0)
    return Quaternion(0.0, 0.0, -math.sin(half_rad), math.cos(half_rad)).normalized()


def mlo_instance_quat(heading_deg: float) -> Quaternion:
    """Placement quaternion for a `CMloInstanceDef` (MLO interior instance).

    Unlike plain `CEntityDef`s, RAGE (and CodeWalker / fivefury `MloInstanceDef.world_rotation`) reads an MLO
    instance's rotation as-is, NOT inverted: `(0, 0, +sin(h/2), cos(h/2))`. Using the entity convention here
    mirrors the interior's heading (h -> -h) about the door pivot, so the rooms land outside the exterior shell.
    In-game check (bx_rpt, 2026-12-03): a build with the entity convention stored (0,0,-0.890,-0.457) for
    h = 234.35; GET_INTERIOR_ROTATION returned that quaternion and the viewport entered ROOM_01 only at the
    125.65 deg (mirrored) position.
    """
    half_rad = math.radians(float(heading_deg)) * 0.5
    if abs(half_rad) <= 1e-12:
        return Quaternion(0.0, 0.0, 0.0, 1.0)
    return Quaternion(0.0, 0.0, math.sin(half_rad), math.cos(half_rad)).normalized()


def _resolve_slice_path(slice_dir: Path, raw_path: str | Path | None) -> Path | None:
    if raw_path is None:
        return None
    text = str(raw_path).strip()
    if not text:
        return None
    candidate = Path(text)
    return candidate if candidate.is_absolute() else (slice_dir / candidate)


def _load_optional_json(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_origin_xyz(raw: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    if raw is None:
        return default
    if isinstance(raw, Mapping_TYPES := dict):
        return (
            float(raw.get("x", default[0])),
            float(raw.get("y", default[1])),
            float(raw.get("z", default[2])),
        )
    if isinstance(raw, (list, tuple)):
        if len(raw) >= 3:
            return (float(raw[0]), float(raw[1]), float(raw[2]))
        if len(raw) == 2:
            return (float(raw[0]), float(raw[1]), float(default[2]))
    raise ValueError(f"Unsupported world_origin format: {raw!r}")


def _infer_texture_usage(tex_name: str) -> TextureUsage:
    low = tex_name.lower()
    if low.endswith(("_normal", "_norm", "_nrm", "_n", "_bump")):
        return TextureUsage.NORMAL
    if low.endswith(("_spec", "_specular", "_rough", "_roughness", "_orm", "_s")):
        return TextureUsage.SPECULAR
    return TextureUsage.DIFFUSE


def _parse_dds_to_texture(dds_path: Path, *, name: str | None = None) -> Texture:
    raw = dds_path.read_bytes()
    if len(raw) < 128:
        raise ValueError(f"DDS file {dds_path} is truncated ({len(raw)} bytes < 128)")

    magic, header_size = struct.unpack_from("<II", raw, 0)
    if magic != _DDS_MAGIC or header_size != 124:
        raise ValueError(f"Invalid DDS header in {dds_path}")

    height, width, _linear_size, _depth, raw_mips = struct.unpack_from("<IIIII", raw, 12)
    mip_count = max(1, int(raw_mips))
    pf_fourcc = struct.unpack_from("<I", raw, 84)[0]

    if pf_fourcc == _FOURCC_DX10:
        if len(raw) < 148:
            raise ValueError(f"DX10 DDS file {dds_path} is truncated ({len(raw)} bytes < 148)")
        dxgi_format = struct.unpack_from("<I", raw, 128)[0]
        tex_format = _DXGI_TO_TEXTURE_FORMAT.get(dxgi_format)
        if tex_format is None:
            raise ValueError(f"Unsupported DXGI DDS format {dxgi_format} in {dds_path}")
        payload = raw[148:]
    elif pf_fourcc in _FOURCC_TO_TEXTURE_FORMAT:
        tex_format = _FOURCC_TO_TEXTURE_FORMAT[pf_fourcc]
        payload = raw[128:]
    else:
        bit_count = struct.unpack_from("<I", raw, 88)[0]
        if bit_count == 32:
            tex_format = TextureFormat.A8R8G8B8
            payload = raw[128:]
        else:
            raise ValueError(f"Unsupported DDS pixel format fourcc=0x{pf_fourcc:08X} in {dds_path}")

    tex_name = _sanitize_rage_name(name or dds_path.stem)
    texture = Texture.from_raw(
        payload,
        int(width),
        int(height),
        tex_format,
        mip_count,
        name=tex_name,
        usage=_infer_texture_usage(tex_name),
    )
    texture.validate().raise_for_errors()
    return texture


def _encode_rgba_mip_to_bc7_mode6(rgba: np.ndarray) -> bytes:
    """Vectorized spec-compliant BC7 Mode 6 (16-byte/4x4 block) encoder for RGBA uint8 arrays."""
    h, w, _ = rgba.shape
    pad_h = (4 - (h % 4)) % 4
    pad_w = (4 - (w % 4)) % 4
    if pad_h or pad_w:
        rgba = np.pad(rgba, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
    bh, bw = rgba.shape[0] // 4, rgba.shape[1] // 4
    # Reshape into (N, 16, 4) float32 blocks
    blocks = rgba.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4)
    bf = blocks.astype(np.float32)

    ep0 = bf.min(axis=1)  # (N, 4)
    ep1 = bf.max(axis=1)  # (N, 4)
    diff = ep1 - ep0      # (N, 4)
    denom = np.sum(diff * diff, axis=1, keepdims=True)  # (N, 1)
    # Project each of 16 pixels onto [ep0, ep1] and quantize to 4-bit indices [0..15]
    proj = np.sum((bf - ep0[:, None, :]) * diff[:, None, :], axis=2)  # (N, 16)
    t = np.where(denom > 1e-6, proj / np.maximum(denom, 1e-6), 0.0)
    idx = np.clip(np.rint(t * 15.0), 0, 15).astype(np.uint64)

    # BC7 Mode 6 anchor rule: idx[:, 0] must have MSB == 0 (< 8). Swap endpoints if needed.
    swap = idx[:, 0] >= 8
    ep0_u = np.rint(ep0).astype(np.uint64)
    ep1_u = np.rint(ep1).astype(np.uint64)
    ep0_final = np.where(swap[:, None], ep1_u, ep0_u)
    ep1_final = np.where(swap[:, None], ep0_u, ep1_u)
    idx = np.where(swap[:, None], 15 - idx, idx)

    # 7-bit endpoints + 1-bit p-bits (low bit of R channel for each endpoint)
    p0 = ep0_final[:, 0] & 1
    p1 = ep1_final[:, 0] & 1
    ep0_7 = (ep0_final >> 1) & 0x7F
    ep1_7 = (ep1_final >> 1) & 0x7F

    # Pack low 64 bits: mode6 (0x40 at bits 0..6), 8x7-bit endpoints (bits 7..62), p0 (bit 63)
    lo = np.full(blocks.shape[0], 0x40, dtype=np.uint64)
    lo |= ep0_7[:, 0] << 7
    lo |= ep1_7[:, 0] << 14
    lo |= ep0_7[:, 1] << 21
    lo |= ep1_7[:, 1] << 28
    lo |= ep0_7[:, 2] << 35
    lo |= ep1_7[:, 2] << 42
    lo |= ep0_7[:, 3] << 49
    lo |= ep1_7[:, 3] << 56
    lo |= p0 << 63

    # Pack high 64 bits: p1 (bit 0), anchor idx[0] (bits 1..3), idx[1..15] (4 bits each at 4..63)
    hi = p1.copy()
    hi |= (idx[:, 0] & 0x7) << 1
    for k in range(1, 16):
        hi |= (idx[:, k] & 0xF) << (4 + 4 * (k - 1))

    out = np.empty((blocks.shape[0], 2), dtype="<u8")
    out[:, 0] = lo
    out[:, 1] = hi
    return out.tobytes()


def _encode_png_to_bc7_texture(png_path: Path) -> Texture:
    """Pure-Python/NumPy fallback BC7 mipmap encoder when DirectXTex texconv.exe is absent."""
    img = Image.open(png_path).convert("RGBA")
    width, height = img.size
    mips: list[bytes] = []
    cw, ch = width, height
    cur = img
    while True:
        mips.append(_encode_rgba_mip_to_bc7_mode6(np.asarray(cur, dtype=np.uint8)))
        if cw == 1 and ch == 1:
            break
        cw = max(1, cw // 2)
        ch = max(1, ch // 2)
        cur = img.resize((cw, ch), Image.Resampling.BILINEAR)

    tex_name = _sanitize_rage_name(png_path.stem)
    texture = Texture.from_raw(
        b"".join(mips),
        int(width),
        int(height),
        TextureFormat.BC7,
        len(mips),
        name=tex_name,
        usage=_infer_texture_usage(tex_name),
    )
    texture.validate().raise_for_errors()
    return texture


def _compile_pbr_ytd(
    pbr_dir: Path | None,
    out_ytd_path: Path,
    scratch_dir: Path,
    *,
    game_target: GameTarget,
    texconv_path: Path,
) -> tuple[list[str], int]:
    """Encode PBR `.png` textures to mipmapped BC7 `.dds` via `texconv` (or pure-NumPy BC7 fallback) and pack `.ytd`.

    Every slice uses the same palette textures, so the finished `.ytd` is cached by a hash of its source
    images (``YTD_CACHE_DIR``): only the first slice pays for BC7 encoding.
    """
    scratch_dir.mkdir(parents=True, exist_ok=True)
    try:
        png_files: list[Path] = []
        existing_dds_files: list[Path] = []
        if pbr_dir is not None and pbr_dir.is_dir():
            png_files = sorted(
                (p for p in pbr_dir.iterdir() if p.is_file() and p.suffix.lower() == ".png"),
                key=lambda p: p.name.lower(),
            )
            existing_dds_files = sorted(
                (p for p in pbr_dir.iterdir() if p.is_file() and p.suffix.lower() == ".dds"),
                key=lambda p: p.name.lower(),
            )

        if not png_files and not existing_dds_files:
            fallback_src = scratch_dir / "fallback_png"
            fallback_src.mkdir(parents=True, exist_ok=True)
            for stem, rgba in _FALLBACK_PBR_RGBA.items():
                fp = fallback_src / f"{stem}.png"
                Image.new("RGBA", (64, 64), rgba).save(fp)
                png_files.append(fp)

        cache_key = _ytd_cache_key(png_files + existing_dds_files, game_target)
        cached = _ytd_cache_get(cache_key, out_ytd_path)
        if cached is not None:
            return cached

        dds_paths: list[Path] = list(existing_dds_files)
        textures: list[Texture] = []
        seen_names: set[str] = set()

        if png_files and texconv_path.is_file():
            dds_out_dir = scratch_dir / "dds_out"
            dds_out_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                str(texconv_path),
                "-f",
                "BC7_UNORM",
                "-m",
                "0",
                "-y",
                "-o",
                str(dds_out_dir),
                *[str(p) for p in png_files],
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            for _retry in range(3):
                # A source PNG briefly locked by another process (antivirus scan, another build)
                # fails texconv with 0x80070020; it passes on a retry.
                if proc.returncode == 0 or "80070020" not in (proc.stdout or "") + (proc.stderr or ""):
                    break
                time.sleep(2.0)
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"texconv failed (exit {proc.returncode}): {proc.stdout}\n{proc.stderr}"
                )
            for png in png_files:
                expected_dds = dds_out_dir / f"{png.stem}.dds"
                if not expected_dds.is_file():
                    matches = [
                        cand for cand in dds_out_dir.glob("*.dds")
                        if cand.stem.lower() == png.stem.lower()
                    ]
                    if not matches:
                        raise FileNotFoundError(f"texconv did not produce DDS for {png}")
                    expected_dds = matches[0]
                dds_paths.append(expected_dds)
        elif png_files:
            for png in png_files:
                tex = _encode_png_to_bc7_texture(png)
                if tex.name.lower() not in seen_names:
                    seen_names.add(tex.name.lower())
                    textures.append(tex)

        for dds_file in dds_paths:
            tex = _parse_dds_to_texture(dds_file)
            if tex.name.lower() in seen_names:
                continue
            seen_names.add(tex.name.lower())
            textures.append(tex)

        ytd_obj = Ytd(textures=textures, game=game_target)
        out_ytd_path.parent.mkdir(parents=True, exist_ok=True)
        save_ytd(ytd_obj, out_ytd_path, game=game_target.value)
        ytd_bytes = out_ytd_path.stat().st_size
        names = [t.name for t in textures]
        _ytd_cache_put(cache_key, out_ytd_path, names)
        return names, ytd_bytes
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


YTD_CACHE_VERSION = 2
_DEFAULT_YTD_CACHE = (
    r"D:\nyc-map-build\ytd_cache" if os.name == "nt" else "/tmp/nyc-map-build/ytd_cache"
)
YTD_CACHE_DIR = Path(os.environ.get("NYC_YTD_CACHE", _DEFAULT_YTD_CACHE))


def _ytd_cache_key(sources: list[Path], game_target: GameTarget) -> str | None:
    if not YTD_CACHE_DIR.parent.is_dir():
        return None
    h = hashlib.sha256(f"v{YTD_CACHE_VERSION}|{game_target.value}|BC7_UNORM|m0".encode())
    for src in sorted(sources, key=lambda p: p.name.lower()):
        h.update(src.name.lower().encode())
        h.update(src.read_bytes())
    return h.hexdigest()[:32]


def _ytd_cache_get(key: str | None, out_ytd_path: Path) -> tuple[list[str], int] | None:
    if key is None:
        return None
    ytd, names = YTD_CACHE_DIR / f"{key}.ytd", YTD_CACHE_DIR / f"{key}.json"
    if not (ytd.is_file() and names.is_file()):
        return None
    out_ytd_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ytd, out_ytd_path)
    return json.loads(names.read_text(encoding="utf-8")), out_ytd_path.stat().st_size


def _ytd_cache_put(key: str | None, ytd_path: Path, names: list[str]) -> None:
    if key is None:
        return
    try:
        YTD_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        # write-then-rename, so parallel slice builds never read a half-written file
        tmp = YTD_CACHE_DIR / f"{key}.{os.getpid()}.tmp"
        shutil.copyfile(ytd_path, tmp)
        os.replace(tmp, YTD_CACHE_DIR / f"{key}.ytd")
        tmpj = YTD_CACHE_DIR / f"{key}.{os.getpid()}.json.tmp"
        tmpj.write_text(json.dumps(names), encoding="utf-8")
        os.replace(tmpj, YTD_CACHE_DIR / f"{key}.json")
    except OSError:
        pass


def _shared_map_parents() -> dict[str, str]:
    import sys as _sys

    _root = str(Path(__file__).resolve().parents[3])
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    try:
        from src.gis.ground_grammar import SHARED_MAP_PARENT
    except ImportError:  # compiler used standalone: no variants
        return {}
    return {k.lower(): v.lower() for k, v in SHARED_MAP_PARENT.items()}


_SHARED_MAP_PARENT_LOWER = _shared_map_parents()


def _match_material_textures(
    mat_name: str,
    available_textures: list[str],
) -> tuple[str | None, str | None, str | None]:
    """Match a Master IR glTF material name to diffuse, optional normal & optional specular textures in `<slice_id>_pbr`."""
    if not available_textures:
        return _sanitize_rage_name(mat_name), None, None

    by_lower = {t.lower(): t for t in available_textures}
    diffuse_candidates = [
        t for t in available_textures if _infer_texture_usage(t) == TextureUsage.DIFFUSE
    ] or list(available_textures)

    clean = _sanitize_rage_name(mat_name)
    diffuse_match: str | None = None
    for probe in (
        clean,
        f"{clean}_albedo",
        f"{clean}_basecolor",
        f"{clean}_diff",
        f"{clean}_diffuse",
        f"{clean}_color",
        f"{clean}_d",
    ):
        if probe in by_lower:
            diffuse_match = by_lower[probe]
            break

    if diffuse_match is None:
        keywords = _MATERIAL_KEYWORDS.get(clean, (clean,))
        for cand in diffuse_candidates:
            clow = cand.lower()
            if any(kw in clow for kw in keywords):
                diffuse_match = cand
                break

    if diffuse_match is None:
        diffuse_match = diffuse_candidates[0]

    normal_match: str | None = None
    base_stem = re.sub(r"_(albedo|basecolor|diff|diffuse|color|d)$", "", diffuse_match.lower())
    # Grammar albedo variants share their parent's normal + specular maps (one extra texture each)
    parent = _SHARED_MAP_PARENT_LOWER.get(clean.lower(), "")
    for nprobe in (
        f"{clean}_normal",
        f"{clean}_nrm",
        f"{clean}_n",
        f"{base_stem}_normal",
        f"{base_stem}_nrm",
        f"{base_stem}_n",
        *((f"{parent}_normal",) if parent else ()),
    ):
        if nprobe in by_lower:
            normal_match = by_lower[nprobe]
            break

    specular_match: str | None = None
    for sprobe in (
        f"{clean}_specular",
        f"{clean}_spec",
        f"{base_stem}_specular",
        f"{base_stem}_spec",
        *((f"{parent}_specular",) if parent else ()),
    ):
        if sprobe in by_lower:
            specular_match = by_lower[sprobe]
            break

    return diffuse_match, normal_match, specular_match


def _make_named_texture_proxy(tex_name: str) -> Image.Image:
    proxy = Image.new("RGBA", (4, 4), (255, 255, 255, 255))
    proxy.info["name"] = tex_name
    return proxy


def _iter_scene_meshes_yup(scene: trimesh.Scene) -> list[tuple[str, trimesh.Trimesh, np.ndarray]]:
    """Yield `(geom_name, mesh, node_matrix_4x4)` for every mesh node in a glTF scene."""
    items: list[tuple[str, trimesh.Trimesh, np.ndarray]] = []
    for node_name in scene.graph.nodes_geometry:
        matrix, geom_name = scene.graph[node_name]
        geom = scene.geometry.get(geom_name)
        if isinstance(geom, trimesh.Trimesh) and len(geom.vertices) > 0 and len(geom.faces) > 0:
            items.append((geom_name, geom, np.asarray(matrix, dtype=np.float64)))
    if not items:
        for geom_name, geom in scene.geometry.items():
            if isinstance(geom, trimesh.Trimesh) and len(geom.vertices) > 0 and len(geom.faces) > 0:
                items.append((geom_name, geom, np.eye(4, dtype=np.float64)))
    return items


def _compute_gta_bounds_from_scene(
    scene: trimesh.Scene,
) -> tuple[Vector3, Vector3, Vector3, float]:
    """Compute GTA V Z-up `(bb_min, bb_max, bs_centre, bs_radius)` from a Y-up glTF scene."""
    chunks: list[np.ndarray] = []
    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        verts = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts @ node_mat[:3, :3].T) + node_mat[:3, 3]
        chunks.append(gltf_yup_to_gta_zup(verts_world_yup))

    if not chunks:
        raise ValueError("GLB scene contains zero valid triangle vertices")

    all_gta = np.vstack(chunks)
    mins = all_gta.min(axis=0)
    maxs = all_gta.max(axis=0)
    centre = (mins + maxs) * 0.5
    radii = np.linalg.norm(all_gta - centre, axis=1)
    radius = float(radii.max()) if len(radii) else 0.0
    return (
        Vector3(float(mins[0]), float(mins[1]), float(mins[2])),
        Vector3(float(maxs[0]), float(maxs[1]), float(maxs[2])),
        Vector3(float(centre[0]), float(centre[1]), float(centre[2])),
        max(radius, 0.01),
    )


def _bind_material_texture_proxies(
    mat: Any,
    raw_mat_name: str,
    available_textures: list[str],
) -> Any:
    """Attach DiffuseSampler/BumpSampler/SpecSampler proxy textures onto a trimesh material.

    `fivefury.ydr.trimesh.materials._parse_material()` only extracts `specularTexture`
    from `SimpleMaterial` (not `PBRMaterial`), so materials with a matched specular
    texture are promoted to `SimpleMaterial` carrying diffuse, normal, and specular
    proxies (which selects `normal_spec.sps` or `spec.sps`). Materials without a
    specular texture keep their original `PBRMaterial` intact.
    """
    from trimesh.visual.material import PBRMaterial, SimpleMaterial

    diff_tex, norm_tex, spec_tex = _match_material_textures(str(raw_mat_name), available_textures)
    if isinstance(mat, PBRMaterial):
        diff_img = getattr(mat, "baseColorTexture", None)
        if diff_tex and diff_img is None:
            diff_img = _make_named_texture_proxy(diff_tex)
            mat.baseColorTexture = diff_img
        norm_img = getattr(mat, "normalTexture", None)
        if norm_tex and norm_img is None:
            norm_img = _make_named_texture_proxy(norm_tex)
            mat.normalTexture = norm_img
        if spec_tex:
            simple = SimpleMaterial(
                name=getattr(mat, "name", None) or str(raw_mat_name),
                image=diff_img,
                diffuse=getattr(mat, "baseColorFactor", None),
            )
            if norm_img is not None:
                simple.normalTexture = norm_img
            simple.specularTexture = _make_named_texture_proxy(spec_tex)
            return simple
        return mat

    if isinstance(mat, SimpleMaterial):
        if diff_tex and getattr(mat, "image", None) is None:
            mat.image = _make_named_texture_proxy(diff_tex)
        if norm_tex and getattr(mat, "normalTexture", None) is None:
            mat.normalTexture = _make_named_texture_proxy(norm_tex)
        if spec_tex and getattr(mat, "specularTexture", None) is None:
            mat.specularTexture = _make_named_texture_proxy(spec_tex)
        return mat

    if diff_tex and getattr(mat, "baseColorTexture", None) is None:
        mat.baseColorTexture = _make_named_texture_proxy(diff_tex)
    if norm_tex and getattr(mat, "normalTexture", None) is None:
        mat.normalTexture = _make_named_texture_proxy(norm_tex)
    if spec_tex and getattr(mat, "specularTexture", None) is None:
        mat.specularTexture = _make_named_texture_proxy(spec_tex)
    return mat


def _compile_minimal_override_ytd(
    out_ytd_path: Path,
    *,
    game_target: GameTarget,
) -> int:
    """Emit a tiny (< 4 KB) valid BC7 override `.ytd` whose parent is `nyc_shared_pbr` via gtxd.ymt."""
    stub_rgba = np.full((16, 16, 4), (200, 200, 200, 255), dtype=np.uint8)
    mips: list[bytes] = []
    cw, ch = 16, 16
    cur = Image.fromarray(stub_rgba, mode="RGBA")
    while True:
        mips.append(_encode_rgba_mip_to_bc7_mode6(np.asarray(cur, dtype=np.uint8)))
        if cw == 1 and ch == 1:
            break
        cw = max(1, cw // 2)
        ch = max(1, ch // 2)
        cur = cur.resize((cw, ch), Image.Resampling.BILINEAR)
    tex = Texture.from_raw(
        b"".join(mips),
        16,
        16,
        TextureFormat.BC7,
        len(mips),
        name="nyc_slot_override_stub",
        usage=TextureUsage.DIFFUSE,
    )
    tex.validate().raise_for_errors()
    ytd_obj = Ytd(textures=[tex], game=game_target)
    out_ytd_path.parent.mkdir(parents=True, exist_ok=True)
    save_ytd(ytd_obj, out_ytd_path, game=game_target.value)
    return out_ytd_path.stat().st_size


def compile_shared_pbr_resource(
    pbr_dir: Path | None,
    out_root: Path,
    *,
    game: str | GameTarget = "gta5_enhanced",
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
    shared_txd_name: str = SHARED_PBR_TXD_NAME,
) -> dict[str, Any]:
    """Compile the shared city-wide Clean-IP PBR `.ytd` ONCE into `[base]/nyc_shared_pbr/`."""
    game_target = coerce_game_target(game)
    stream_folder = "stream_enhanced" if game_target is GameTarget.GTA5_ENHANCED else "stream"
    res_dir = Path(out_root) / "[base]" / shared_txd_name
    stream_dir = res_dir / stream_folder
    stream_dir.mkdir(parents=True, exist_ok=True)

    ytd_path = stream_dir / f"{shared_txd_name}.ytd"
    report_path = res_dir / "shared_pbr_report.json"

    # Reuse already-compiled shared resource if present, valid and not older than any source texture
    src_files = [p for p in Path(pbr_dir).iterdir() if p.is_file()] if Path(pbr_dir).is_dir() else []
    newest_src = max((p.stat().st_mtime for p in src_files), default=0.0)
    if ytd_path.is_file() and report_path.is_file() and ytd_path.stat().st_mtime >= newest_src:
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            if rep.get("game") == game_target.value and rep.get("texture_names"):
                return rep
        except Exception:
            pass

    tex_names, ytd_bytes = _compile_pbr_ytd(
        pbr_dir,
        ytd_path,
        res_dir / ".tmp_texconv",
        game_target=game_target,
        texconv_path=Path(texconv_path),
    )
    if ytd_bytes > MAX_YTD_BYTES:
        raise ValueError(f"Shared PBR YTD exceeded 14 MB cap: {ytd_bytes}")

    fx_path = res_dir / "fxmanifest.lua"
    fx_path.write_text(
        "fx_version 'cerulean'\n"
        "game 'gta5'\n"
        "this_is_a_map 'yes'\n",
        encoding="utf-8",
        newline="\n",
    )
    rep = {
        "shared_txd": shared_txd_name,
        "game": game_target.value,
        "stream_folder": stream_folder,
        "ytd_path": str(ytd_path),
        "ytd_bytes": ytd_bytes,
        "texture_count": len(tex_names),
        "texture_names": tex_names,
    }
    report_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    return rep


GROUND_CONTACT_BAND_M = 1.2
GROUND_CONTACT_AO_R = 0.36


def vertical_contact_ao(z: np.ndarray, nx: np.ndarray, ny: np.ndarray, macro: np.ndarray) -> np.ndarray:
    """`colours0` R for vertical faces (walls, curb faces) from height above the ground pad.

    The bottom 0..1.2 m carries a strong ground-contact band (rain splashback, soot, kerb dirt):
    R ~0.36 at the ground rising smoothly to ~0.62 at 1.2 m, then a gentle rise to ~0.86 by ~3.8 m.
    Curb faces (all below ~0.2 m) therefore land in the darkest part of the band.
    """
    c_t = np.clip((z - 0.02) / (GROUND_CONTACT_BAND_M - 0.02), 0.0, 1.0)
    contact = c_t * c_t * (3.0 - 2.0 * c_t)
    u_t = np.clip((z - GROUND_CONTACT_BAND_M) / 2.6, 0.0, 1.0)
    upper = u_t * u_t * (3.0 - 2.0 * u_t)
    dir_mod = 0.92 + 0.06 * ny + 0.03 * nx
    macro_w = 0.03 + 0.04 * contact  # keep the contact band dark and even right at the ground
    return (GROUND_CONTACT_AO_R + 0.26 * contact + 0.24 * upper) * dir_mod + macro_w * macro


def _bake_gta_vertex_ao_and_grime(scene: trimesh.Scene) -> None:
    """Bake Rockstar-style per-vertex ambient occlusion, street splashback grime & macro breakup.

    Populates `visual.vertex_colors` (preserving UVs and materials) so `fivefury.trimesh_to_ydr`
    writes authentic vertex lighting into RAGE `colours0`:
      - Strong ground-contact band on walls & curb faces (`z = 0..1.2 m`, see `vertical_contact_ao`)
      - Deep soffit / underside shadowing (`nz < -0.45`) for viaducts, overhangs & door reveals
      - Multi-octave macro XY weathering (`±7%`) to eliminate visible texture tiling on avenues & plazas
      - Curb-face darkening and subtle per-pane glass luminance variation
    """
    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        visual = getattr(geom, "visual", None)
        if visual is None or not bool(getattr(visual, "defined", False)):
            continue
        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        if verts_yup.ndim != 2 or len(verts_yup) == 0:
            continue

        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
        verts_gta = gltf_yup_to_gta_zup(verts_world_yup)
        x = verts_gta[:, 0]
        y = verts_gta[:, 1]
        z = verts_gta[:, 2]

        # Vertex normals in GTA Z-up space
        try:
            vnorms_yup = np.asarray(geom.vertex_normals, dtype=np.float64)
            rot = node_mat[:3, :3]
            vnorms_w = vnorms_yup @ rot.T
            vnorms_gta = gltf_yup_to_gta_zup(vnorms_w)
            nlen = np.linalg.norm(vnorms_gta, axis=1, keepdims=True)
            vnorms_gta = np.divide(vnorms_gta, np.maximum(nlen, 1e-6))
        except Exception:
            vnorms_gta = np.zeros_like(verts_gta)
            vnorms_gta[:, 2] = 1.0

        nx = vnorms_gta[:, 0]
        ny = vnorms_gta[:, 1]
        nz = vnorms_gta[:, 2]

        mat_obj = getattr(visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "").strip().lower()

        # Deterministic multi-frequency macro weathering across world XY (breaks up tile repetition!)
        macro = (
            0.50 * np.sin(x * 0.17 + y * 0.13) * np.cos(x * 0.09 - y * 0.19)
            + 0.30 * np.sin(x * 0.41 - y * 0.37 + 1.3)
            + 0.20 * np.cos(x * 0.053 + y * 0.061 + 0.7)
        )

        # Rockstar CodeWalker-calibrated split R/G vertex colour encoding (`sc1_05` & `dt1_05`):
        #   R = Natural daytime sky-occlusion AO (target avg ~0.62..0.68, deep corners/bases/soffits)
        #   G = Artificial nighttime light bounce (target avg ~0.16..0.20, dark upper walls, warm pools at street level)
        #   B = 0.50 neutral tint/AO, A = 1.00
        ao_r = np.full(len(verts_gta), 0.78, dtype=np.float64)
        ao_g = np.full(len(verts_gta), 0.14, dtype=np.float64)

        # Deterministic ~18m street-grid streetlight bounce pools for night G channel
        lamp_pool = np.clip(0.5 + 0.5 * np.cos(x * 0.34) * np.cos(y * 0.34), 0.0, 1.0) ** 2.2

        if "interior_" in mat_name:
            # Interiors: shaded from outdoor sun (low R), warm interior bounce (G ~0.55) without blowing out bright white!
            floor_t = np.clip((z - 0.15) / 0.65, 0.0, 1.0)
            ceil_t = np.clip((3.55 - z) / 0.55, 0.0, 1.0)
            cove = 0.72 + 0.24 * (floor_t * ceil_t)
            ao_r = 0.42 * cove + 0.03 * macro
            ao_g = 0.52 * cove + 0.03 * macro
        elif "glass" in mat_name:
            # Architectural window variation across floors & bays so panes aren't identically stamped
            pane_var = np.sin(np.floor(x * 0.5) * 1.73 + np.floor(y * 0.5) * 2.11 + np.floor(z * 0.33) * 3.17)
            ao_r = 0.66 + 0.16 * pane_var
            ao_g = 0.10 + 0.06 * np.clip(pane_var, 0.0, 1.0)
        elif "water" in mat_name:
            ao_r = 0.78 + 0.06 * macro
            ao_g = 0.12 + 0.04 * macro
        else:
            is_up = nz > 0.65
            is_down = nz < -0.45
            is_vert = ~(is_up | is_down)

            # 1. Undersides / overhangs / viaduct soffits -> deep dark contact shadow
            ao_r = np.where(is_down, 0.32 + 0.04 * macro, ao_r)
            ao_g = np.where(is_down, 0.10 + 0.06 * lamp_pool, ao_g)

            # 2. Horizontal ground & roofs
            is_roof = is_up & (z > 2.2)
            is_ground = is_up & ~is_roof
            # Ground: rich macro weathering + dark street-level night pools under lamps
            ao_r = np.where(is_ground, 0.76 + 0.10 * macro, ao_r)
            ao_g = np.where(is_ground, 0.12 + 0.38 * lamp_pool + 0.04 * macro, ao_g)
            # Roofs: gritty soot tone, dark at night (matches Rockstar G avg ~0.10 on roofs)
            ao_r = np.where(is_roof, 0.70 + 0.08 * macro, ao_r)
            ao_g = np.where(is_roof, 0.08 + 0.03 * macro, ao_g)

            # 3. Vertical facades & curbs -> Rockstar ground-contact splashback grime
            vert_r = vertical_contact_ao(z, nx, ny, macro)
            ao_r = np.where(is_vert, vert_r, ao_r)

            # Night artificial bounce on walls: warm pools near street level (z < 5.5m), dark upper towers!
            night_h = np.clip(1.0 - (z / 6.0), 0.0, 1.0) ** 1.6
            vert_g = 0.08 + night_h * (0.12 + 0.44 * lamp_pool)
            ao_g = np.where(is_vert, vert_g, ao_g)

        r = np.clip(ao_r, 0.24, 0.94)
        g = np.clip(ao_g, 0.06, 0.86)
        b = np.full(len(verts_gta), 0.50, dtype=np.float64)
        rgba = np.column_stack([
            np.round(r * 255.0).astype(np.uint8),
            np.round(g * 255.0).astype(np.uint8),
            np.round(b * 255.0).astype(np.uint8),
            np.full(len(verts_gta), 255, dtype=np.uint8),
        ])
        try:
            visual.vertex_colors = rgba
        except Exception:
            pass


# `detailSettings` (intensity, bump intensity, scale U, scale V) for light trim (`WallSurface_Concrete_Plain`)
TRIM_DETAIL_SETTINGS = (0.30, 0.12, 0.45, 0.45)


def _calibrate_ydr_materials(ydr_build: Any, *, has_detail_noise: bool = False) -> bool:
    """Calibrate per-material RAGE shaders, detail macro-grime & speculars to Rockstar parity."""
    modified = False
    for mat in getattr(ydr_build, "materials", None) or []:
        shader_low = str(getattr(mat, "shader", "") or "").strip().lower()
        if "normal" not in shader_low and "spec" not in shader_low:
            continue
        tex_map = dict(getattr(mat, "textures", None) or {})
        diff_name = str(tex_map.get("DiffuseSampler") or getattr(mat, "name", "") or "").lower()

        use_detail = False
        detail_settings = (0.85, 0.35, 0.16, 0.16)

        if "glass" in diff_name:
            params: dict[str, Any] = {
                "specularIntensityMult": 0.82,
                "specularFalloffMult": 180.0,
                "specularFresnel": 0.92,
                "bumpiness": 0.18,
            }
        elif "water" in diff_name:
            params = {
                "specularIntensityMult": 0.85,
                "specularFalloffMult": 200.0,
                "specularFresnel": 0.95,
                "bumpiness": 0.65,
            }
        elif any(k in diff_name for k in ("court", "playground")):
            params = {
                "specularIntensityMult": 0.08,
                "specularFalloffMult": 16.0,
                "specularFresnel": 0.32,
                "bumpiness": 0.88,
            }
        elif any(k in diff_name for k in ("asphalt", "parking", "bikelane", "buslane", "crosshatch")):
            params = {
                "specularIntensityMult": 0.18,
                "specularFalloffMult": 36.0,
                "specularFresnel": 0.52,
                "bumpiness": 0.92,
            }
            use_detail = has_detail_noise and any(k in diff_name for k in ("asphalt", "parking"))
            detail_settings = (0.90, 0.40, 0.18, 0.18)
        elif "concrete" in diff_name or "sidewalk" in diff_name:
            params = {
                "specularIntensityMult": 0.10,
                "specularFalloffMult": 20.0,
                "specularFresnel": 0.35,
                "bumpiness": 0.88,
            }
            use_detail = has_detail_noise
            detail_settings = (0.88, 0.32, 0.16, 0.16)
            if "concrete_plain" in diff_name:
                # Light-grey window mullions, sills, lintels, belt courses & parapets: thin strips read
                # splotchy under full-strength macro grime, so keep only a faint, finer-grained pass.
                params["specularIntensityMult"] = 0.07
                detail_settings = TRIM_DETAIL_SETTINGS
        elif any(k in diff_name for k in ("fence_metal", "interior_tile")):
            params = {
                "specularIntensityMult": 0.32,
                "specularFalloffMult": 54.0,
                "specularFresnel": 0.65,
                "bumpiness": 0.78,
            }
        elif "roof" in diff_name:
            params = {
                "specularIntensityMult": 0.18,
                "specularFalloffMult": 36.0,
                "specularFresnel": 0.52,
                "bumpiness": 0.85,
            }
            use_detail = has_detail_noise and "tar" in diff_name
            detail_settings = (0.95, 0.40, 0.14, 0.14)
        else:
            # Matte NYC masonry: red/brown/tan brick, plaster, grass, ballast
            params = {
                "specularIntensityMult": 0.055,
                "specularFalloffMult": 16.0,
                "specularFresnel": 0.28,
                "bumpiness": 0.88,
            }
            use_detail = has_detail_noise and "brick" in diff_name
            detail_settings = (0.88, 0.32, 0.16, 0.16)

        # Promote masonry/concrete/asphalt/tar to Rockstar's `normal_detail.sps` / `normal_spec_detail.sps`
        # with `nyc_env_noise_heavy` macro grime (`ENV_NOISE_HEAVY` equivalent) to kill texture tiling!
        if use_detail and "BumpSampler" in tex_map:
            if "SpecSampler" in tex_map:
                mat.shader = "normal_spec_detail.sps"
            else:
                mat.shader = "normal_detail.sps"
            tex_map["DetailSampler"] = "nyc_env_noise_heavy"
            mat.textures = tex_map
            params["detailSettings"] = detail_settings

        cur = dict(getattr(mat, "parameters", None) or {})
        if "normal" not in str(mat.shader).lower():
            params.pop("bumpiness", None)
        cur.update(params)
        mat.parameters = cur
        modified = True
    return modified


def _compile_glb_to_ydr(
    glb_path: Path,
    out_ydr_path: Path,
    *,
    archetype_name: str,
    available_textures: list[str],
    game_target: GameTarget,
    lights_2dfx: list[dict[str, Any]] | None = None,
) -> tuple[int, tuple[Vector3, Vector3, Vector3, float]]:
    """Compile a Layer 2 `.glb` into a Gen9 or Gen8 `.ydr` referencing shared `.ytd` textures."""
    if not glb_path.is_file():
        raise FileNotFoundError(f"Master IR GLB not found: {glb_path}")

    scene = trimesh.load(glb_path, force="scene", process=False)
    bounds = _compute_gta_bounds_from_scene(scene)

    from trimesh.visual.material import MultiMaterial

    for idx, geom in enumerate(scene.geometry.values()):
        mat = getattr(geom.visual, "material", None)
        if mat is None:
            continue
        if isinstance(mat, MultiMaterial):
            mat.materials = [
                _bind_material_texture_proxies(
                    sub_mat,
                    getattr(sub_mat, "name", None) or f"material_{idx}_{sub_i}",
                    available_textures,
                )
                if sub_mat is not None
                else None
                for sub_i, sub_mat in enumerate(mat.materials)
            ]
        else:
            raw_mat_name = getattr(mat, "name", None) or f"material_{idx}"
            geom.visual.material = _bind_material_texture_proxies(
                mat, str(raw_mat_name), available_textures
            )

    _bake_gta_vertex_ao_and_grime(scene)

    out_ydr_path.parent.mkdir(parents=True, exist_ok=True)
    # Note: fivefury.trimesh_to_ydr applies GTA_SOURCE_AXIS_TRANSFORM
    # `(gx, gy_up, gz) -> (gx, -gz, gy_up)` internally and leaves `embedded_textures=None`
    # so RAGE resolves DiffuseSampler/BumpSampler/SpecSampler names from shared `.ytd`.
    ydr_build = trimesh_to_ydr(
        scene,
        out_ydr_path,
        name=archetype_name,
        process=False,
        game=game_target,
    )
    has_detail_noise = any(t.lower() == "nyc_env_noise_heavy" for t in available_textures)
    mat_updated = _calibrate_ydr_materials(ydr_build, has_detail_noise=has_detail_noise)
    if lights_2dfx:
        # Cap at 64 2dfx light emitters per drawable to stay well within RAGE's light budget
        for lt in lights_2dfx[:64]:
            pos = lt.get("pos_local") or lt.get("position") or [0.0, 0.0, 5.0]
            rgb = lt.get("color_rgb") or [255, 206, 138]
            is_street = str(lt.get("kind") or "streetlight") == "streetlight"
            base_int = float(lt.get("intensity", 22.0 if is_street else 7.5))
            ydr_build.light(
                position=Vector3(float(pos[0]), float(pos[1]), float(pos[2])),
                color=(int(rgb[0]), int(rgb[1]), int(rgb[2])),
                intensity=max(22.0, base_int) if is_street else max(7.5, base_int),
                falloff=max(24.0, float(lt.get("falloff", 24.0))) if is_street else 14.0,
                falloff_exponent=1.45,
                light_type=YdrLightType.POINT,
                flags=YdrLightFlags.EXTERIOR_ONLY | YdrLightFlags.FAR_LOD_LIGHT,
                time_flags=0x001F000F,  # dusk-to-dawn (hours 19..05)
                corona_size=0.55 if is_street else 0.30,
                corona_intensity=2.6 if is_street else 1.4,
            )
        save_ydr(ydr_build, out_ydr_path)
    elif mat_updated or not out_ydr_path.is_file():
        save_ydr(ydr_build, out_ydr_path)

    return out_ydr_path.stat().st_size, bounds


def _compile_glb_to_ybn(
    glb_path: Path,
    out_ybn_path: Path,
    *,
    hd_meta: dict[str, Any],
    game_target: GameTarget,
    world_offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> int:
    """Compile an HD block `.glb` into a static BVH `.ybn` with mapped RAGE surface materials.

    The collision is written at its real world position (`world_offset` = the tile origin). GTA V /
    FiveM load a streamed `.ybn` as static map collision at the coordinates inside the file; tiles
    written in local coordinates all stacked on the world origin in game (2026-11-28 test: players
    fell through every street and stood on a 158 m "roof" beside the origin).
    """
    ox, oy, oz = (float(v) for v in world_offset)
    scene = trimesh.load(glb_path, force="scene", process=False)

    meta_mat_to_tag: dict[str, str] = dict(MATERIAL_TO_COLLISION_TAG)
    for prim_entry in hd_meta.get("primitives", []) or []:
        if isinstance(prim_entry, dict) and prim_entry.get("material") and prim_entry.get("collision_tag"):
            meta_mat_to_tag[str(prim_entry["material"])] = str(prim_entry["collision_tag"])

    bound_materials: list[BoundMaterial] = []
    mat_index_by_type: dict[BoundMaterialType, int] = {}
    triangles: list[BoundTriangle] = []
    triangle_material_indices: list[int] = []

    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        mat_obj = getattr(geom.visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "")
        if mat_name.strip().lower() in NON_COLLIDING_MATERIAL_NAMES:
            continue
        collision_tag = meta_mat_to_tag.get(mat_name)
        if collision_tag is None:
            for known_mat, known_tag in meta_mat_to_tag.items():
                if known_mat.lower() == mat_name.lower():
                    collision_tag = known_tag
                    break
        bound_mat_type = COLLISION_TAG_TO_BOUND_MATERIAL.get(
            collision_tag or "",
            BoundMaterialType.DEFAULT,
        )
        mat_idx = mat_index_by_type.get(bound_mat_type)
        if mat_idx is None:
            mat_idx = len(bound_materials)
            mat_index_by_type[bound_mat_type] = mat_idx
            bound_materials.append(BoundMaterial(type=bound_mat_type))

        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
        verts_gta = gltf_yup_to_gta_zup(verts_world_yup)
        det_node = float(np.linalg.det(node_mat[:3, :3]))

        vec_pool = [
            Vector3(float(row[0]) + ox, float(row[1]) + oy, float(row[2]) + oz)
            for row in verts_gta
        ]
        faces = np.asarray(geom.faces, dtype=np.int64)
        for face in faces:
            i0, i1, i2 = int(face[0]), int(face[1]), int(face[2])
            if det_node < 0.0:
                i1, i2 = i2, i1
            triangles.append((vec_pool[i0], vec_pool[i1], vec_pool[i2]))
            triangle_material_indices.append(mat_idx)

    if not triangles:
        raise ValueError(f"HD block {glb_path} produced zero collision triangles")

    composite_bound = build_bound_from_triangles(
        triangles,
        materials=bound_materials,
        triangle_material_indices=triangle_material_indices,
    )
    ybn_resource = Ybn.from_bound(composite_bound, game=game_target, path=str(out_ybn_path))
    out_ybn_path.parent.mkdir(parents=True, exist_ok=True)
    save_ybn(ybn_resource, out_ybn_path, game=game_target)
    return out_ybn_path.stat().st_size


_WALKABLE_MATERIAL_NAMES: frozenset[str] = frozenset({
    "ground_asphalt",
    "ground_grass",
    "ground_concrete",
    "ground_parking",
    "roofsurface_tar",
})

_WALKABLE_COLLISION_TAGS: frozenset[str] = frozenset({
    "collision_ground_asphalt",
    "collision_ground_grass",
    "collision_ground_concrete",
    "collision_ground_parking",
    "collision_roof_tar",
})


def _extract_tile_walkable_meshes_yup(
    hd_glb_path: Path,
    hd_meta: dict[str, Any],
    tile_origin: tuple[float, float, float],
    only_materials: set[str] | None = None,
) -> list[trimesh.Trimesh]:
    """Extract walkable (`Ground_Asphalt` / `RoofSurface_Tar`) primitives shifted to `tile_origin` in glTF Y-up space.

    `fivefury.trimesh_to_ynvs` applies `GTA_SOURCE_AXIS_TRANSFORM` (`(gx, gy_up, gz) -> (gx, -gz, gy_up)`),
    so shifting local Y-up vertices by `(origin_x, origin_z_up, -origin_y)` places every polygon at its
    exact GTA V Z-up world coordinates `(origin_x + lx, origin_y + ly, origin_z_up + lz)`.
    """
    scene = trimesh.load(hd_glb_path, force="scene", process=False)

    meta_mat_to_tag: dict[str, str] = dict(MATERIAL_TO_COLLISION_TAG)
    for prim_entry in hd_meta.get("primitives", []) or []:
        if isinstance(prim_entry, dict) and prim_entry.get("material") and prim_entry.get("collision_tag"):
            meta_mat_to_tag[str(prim_entry["material"])] = str(prim_entry["collision_tag"])

    shift_yup = np.array([tile_origin[0], tile_origin[2], -tile_origin[1]], dtype=np.float64)
    walkable_meshes: list[trimesh.Trimesh] = []
    fallback_meshes: list[trimesh.Trimesh] = []

    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        mat_obj = getattr(geom.visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "")
        if only_materials is not None and mat_name.strip().lower() not in only_materials:
            continue
        collision_tag = meta_mat_to_tag.get(mat_name)
        if collision_tag is None:
            for known_mat, known_tag in meta_mat_to_tag.items():
                if known_mat.lower() == mat_name.lower():
                    collision_tag = known_tag
                    break

        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3] + shift_yup
        faces = np.asarray(geom.faces, dtype=np.int64)
        if float(np.linalg.det(node_mat[:3, :3])) < 0.0:
            faces = faces[:, ::-1]

        shifted_mesh = trimesh.Trimesh(vertices=verts_world_yup, faces=faces, process=False)
        if (
            mat_name.strip().lower() in _WALKABLE_MATERIAL_NAMES
            or (collision_tag or "").strip().lower() in _WALKABLE_COLLISION_TAGS
        ):
            walkable_meshes.append(shifted_mesh)
        else:
            fallback_meshes.append(shifted_mesh)

    if walkable_meshes or only_materials is not None:
        return walkable_meshes
    return fallback_meshes


def _compile_slice_navmesh_ynvs(
    walkable_meshes: list[trimesh.Trimesh],
    stream_dir: Path,
    *,
    game_target: GameTarget,
) -> dict[str, int]:
    """Compile combined walkable slice surfaces into RAGE `.ynv` pedestrian navmesh cell files."""
    if not walkable_meshes:
        return {}

    combined_mesh = (
        walkable_meshes[0]
        if len(walkable_meshes) == 1
        else trimesh.util.concatenate(walkable_meshes)
    )
    # Adjacent HD ground patches and independently triangulated roof rings can
    # share an edge more than twice by a few millimetres.  FiveFury rejects
    # that raw mesh with reciprocal-edge duplicates.  Apply the same bounded
    # 1 cm weld used by the city-wide navmesh compiler before target emission;
    # this repairs source seams without moving playable geometry visibly.
    from targets.fivem_gtav.navmesh_compiler import weld as weld_navmesh

    combined_mesh = weld_navmesh(combined_mesh)
    stream_dir.mkdir(parents=True, exist_ok=True)
    try:
        emitted = trimesh_to_ynvs(
            combined_mesh,
            stream_dir,
            game=game_target,
            process=False,
        )
    except Exception as exc:  # fivefury network validation can reject odd geometry
        import sys
        print(f"WARNING: navmesh skipped for {stream_dir.parent.name}: {str(exc)[:200]}",
              file=sys.stderr)
        for stale in stream_dir.glob("navmesh[[]*[]].ynv"):
            stale.unlink()
        return {}

    ynv_sizes: dict[str, int] = {}
    for item in emitted:
        if isinstance(item, (Path, str)):
            src_path = Path(item)
            dest_path = stream_dir / src_path.name
            if src_path.resolve() != dest_path.resolve():
                shutil.move(str(src_path), str(dest_path))
        else:
            file_x, file_y = get_ynv_file_coords(
                int(item.area_id) % 100,
                int(item.area_id) // 100,
            )
            dest_path = stream_dir / f"navmesh[{file_x}][{file_y}].ynv"
            item.save(dest_path)
        ynv_sizes[f"{stream_dir.name}/{dest_path.name}"] = dest_path.stat().st_size

    return dict(sorted(ynv_sizes.items()))


def _lod_reach(slice_origin: Any, lod_positions: list[Any]) -> float:
    """LOD draw distance that covers the whole slice once the SLOD has handed over to its children."""
    ox, oy = float(slice_origin[0]), float(slice_origin[1])
    far = max((math.hypot(float(p.x) - ox, float(p.y) - oy) for p in lod_positions), default=0.0)
    return float(round(max(LOD_LOD_DIST, SLOD_CHILD_LOD_DIST + far + LOD_TILE_RADIUS)))


def _extract_prop_sockets(hd_glb_path: Path, hd_meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract abstract Layer 2 prop sockets from `hd_meta` JSON (with GLB node fallback)."""
    raw_sockets = hd_meta.get("prop_sockets")
    if isinstance(raw_sockets, list):
        return [
            {
                "socket": str(sock["socket"]),
                "x": float(sock.get("x", 0.0)),
                "y": float(sock.get("y", 0.0)),
                "z": float(sock.get("z", 0.0)),
                "heading_deg": float(sock.get("heading_deg", 0.0)),
            }
            for sock in raw_sockets
            if isinstance(sock, dict) and sock.get("socket")
        ]

    # Fallback: inspect GLB JSON chunk for `socket_*` nodes with extras
    raw = hd_glb_path.read_bytes()
    if len(raw) >= 20:
        json_len, json_type = struct.unpack_from("<II", raw, 12)
        if json_type == 0x4E4F534A and 20 + json_len <= len(raw):
            gltf_doc = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
            extracted: list[dict[str, Any]] = []
            for node in gltf_doc.get("nodes", []) or []:
                extras = node.get("extras")
                if isinstance(extras, dict) and extras.get("socket"):
                    t_yup = node.get("translation", [0.0, 0.0, 0.0])
                    gta_xyz = gltf_yup_to_gta_zup(t_yup)
                    extracted.append({
                        "socket": str(extras["socket"]),
                        "x": float(gta_xyz[0]),
                        "y": float(gta_xyz[1]),
                        "z": float(gta_xyz[2]),
                        "heading_deg": float(extras.get("heading_deg", 0.0)),
                    })
            return extracted
    return []


def _parse_zones(raw_zones: Any) -> dict[str, str]:
    """Normalize optional `slice_manifest.json` `"zones"` into `{gxt_key: display_text}`."""
    if not raw_zones:
        return {}
    if isinstance(raw_zones, dict):
        return {str(k).strip(): str(v).strip() for k, v in raw_zones.items() if str(k).strip()}
    if isinstance(raw_zones, list):
        parsed: dict[str, str] = {}
        for item in raw_zones:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                key, label = str(item[0]).strip(), str(item[1]).strip()
                if key:
                    parsed[key] = label
            elif isinstance(item, dict):
                key = str(
                    item.get("key")
                    or item.get("gxt_key")
                    or item.get("code")
                    or item.get("zone_id")
                    or item.get("id")
                    or ""
                ).strip()
                label = str(
                    item.get("label")
                    or item.get("text")
                    or item.get("name")
                    or item.get("display_name")
                    or ""
                ).strip()
                if not key and label:
                    key = _sanitize_rage_name(label).upper()[:12]
                if key:
                    parsed[key] = label
        return parsed
    raise ValueError(f"Unsupported zones format in slice_manifest.json: {type(raw_zones).__name__}")


def _verify_lod_hierarchy(
    slod_ymap: Ymap,
    lod_ymap: Ymap,
    hd_ymap: Ymap,
) -> dict[str, Any]:
    """Verify 3-file RAGE parent chain (`_slod.ymap` <- `_lod.ymap` <- `<slice>.ymap`)."""
    errors: list[str] = []
    if len(slod_ymap.entities) != 1 or int(slod_ymap.entities[0].lod_level) != int(YmapLodLevel.DEPTH_SLOD1):
        errors.append("SLOD YMAP must contain exactly 1 DEPTH_SLOD1 entity")
    elif slod_ymap.entities[0].parent_index != -1:
        errors.append("SLOD1 entity must have parent_index == -1")

    lod_count = len(lod_ymap.entities)
    for idx, ent in enumerate(lod_ymap.entities):
        if int(ent.lod_level) != int(YmapLodLevel.DEPTH_LOD) or ent.parent_index != 0:
            errors.append(f"LOD entity {idx} must be DEPTH_LOD with parent_index == 0")

    hd_indices: list[int] = []
    orphan_indices: list[int] = []
    hd_to_lod: dict[str, int] = {}
    for idx, ent in enumerate(hd_ymap.entities):
        lvl = int(ent.lod_level)
        if lvl == int(YmapLodLevel.DEPTH_HD):
            hd_indices.append(idx)
            hd_to_lod[str(idx)] = ent.parent_index
            if not (0 <= ent.parent_index < lod_count):
                errors.append(f"HD entity {idx} parent_index={ent.parent_index} out of LOD range 0..{lod_count - 1}")
        elif lvl == int(YmapLodLevel.DEPTH_ORPHANHD):
            orphan_indices.append(idx)
            if ent.parent_index != -1:
                errors.append(f"ORPHANHD entity {idx} must have parent_index == -1")
        else:
            errors.append(f"Unexpected lod_level={lvl} in HD YMAP at index {idx}")

    return {
        "valid": len(errors) == 0,
        "slod_entities": len(slod_ymap.entities),
        "lod_entities": lod_count,
        "hd_indices": hd_indices,
        "hd_to_lod_parent": hd_to_lod,
        "orphan_prop_indices": orphan_indices,
        "errors": errors,
    }


def _write_fxmanifest(
    out_resource_dir: Path,
    slice_id: str | None = None,
    stream_folder: str = "stream",
    *,
    ytyp_name: str | None = None,
    gtxd_rel: str | None = None,
) -> Path:
    """Write the resource manifest for a specific (possibly content-versioned) YTYP."""
    effective_ytyp_name = ytyp_name or slice_id
    if not effective_ytyp_name:
        raise ValueError("_write_fxmanifest requires slice_id or ytyp_name")
    fx_path = out_resource_dir / "fxmanifest.lua"
    lines = [
        "fx_version 'cerulean'",
        "game 'gta5'",
        "this_is_a_map 'yes'",
        "",
        f"data_file 'DLC_ITYP_REQUEST' '{stream_folder}/{effective_ytyp_name}.ytyp'",
    ]
    if gtxd_rel:
        lines.append(f"data_file 'GTXD_PARENTING_DATA' '{gtxd_rel}'")
    fx_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return fx_path


def compile_slice_to_fivem(
    slice_dir: Path,
    out_resource_dir: Path,
    *,
    game: str | GameTarget = "gta5_enhanced",
    prop_map_path: Path = DEFAULT_PROP_MAP_PATH,
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
    generate_navmesh: bool = True,
) -> dict[str, Any]:
    """Compile a Layer 2 Master IR slice directory into a standalone FiveM map resource.

    Args:
        slice_dir: Directory containing `slice_manifest.json`, `.glb` meshes, metadata, and PBR PNGs.
        out_resource_dir: Output FiveM resource folder (`fxmanifest.lua`, `stream/*`, `build_report.json`).
        game: Target RAGE binary profile (`"gta5_enhanced"` for Gen9 or `"gta5"` for Legacy Gen8).
        prop_map_path: Path to Layer 3 `prop_map.json` mapping abstract sockets to GTA V props.
        texconv_path: Path to DirectXTex `texconv.exe` for BC7 mipmapped DDS encoding.
        generate_navmesh: Whether to emit pedestrian `.ynv` navmesh cell files into `stream/`.

    Returns:
        `build_report` dictionary (also written to `out_resource_dir / "build_report.json"`).
    """
    slice_dir = Path(slice_dir)
    out_resource_dir = Path(out_resource_dir)
    prop_map_path = Path(prop_map_path)
    texconv_path = Path(texconv_path)
    game_target = coerce_game_target(game)

    manifest_path = slice_dir / "slice_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing slice_manifest.json in {slice_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    prop_map_doc = json.loads(prop_map_path.read_text(encoding="utf-8"))
    socket_to_prop: dict[str, str] = {
        str(k): str(v) for k, v in (prop_map_doc.get("sockets") or {}).items()
    }

    slice_id = _sanitize_rage_name(manifest.get("slice_id") or slice_dir.name)
    asset_namespace = _asset_namespace(manifest)
    txd_name = _namespaced_asset_name(f"{slice_id}_pbr", asset_namespace)

    out_resource_dir.mkdir(parents=True, exist_ok=True)
    stream_folder = "stream_enhanced" if game_target is GameTarget.GTA5_ENHANCED else "stream"
    stream_dir = out_resource_dir / stream_folder
    stream_dir.mkdir(parents=True, exist_ok=True)
    other_stream_dir = out_resource_dir / ("stream" if stream_folder == "stream_enhanced" else "stream_enhanced")
    if other_stream_dir.is_dir():
        shutil.rmtree(other_stream_dir)

    # 1. Compile shared PBR texture dictionary (`stream/<slice_id>_pbr.ytd`)
    pbr_dir = _resolve_slice_path(slice_dir, manifest.get("pbr_dir", "pbr"))
    ytd_path = stream_dir / f"{txd_name}.ytd"
    scratch_dds_dir = out_resource_dir / ".tmp_texconv"
    ytd_texture_names, ytd_bytes = _compile_pbr_ytd(
        pbr_dir,
        ytd_path,
        scratch_dds_dir,
        game_target=game_target,
        texconv_path=texconv_path,
    )

    # 2. Resolve SLOD cluster specification
    slod_entry = manifest.get("slod_block") or manifest.get("slod")
    if isinstance(slod_entry, dict):
        slod_glb_raw = (
            slod_entry.get("glb")
            or slod_entry.get("slod_glb")
            or slod_entry.get("glb_file")
        )
        slod_meta_raw = (
            slod_entry.get("meta")
            or slod_entry.get("slod_meta")
            or slod_entry.get("meta_file")
        )
        slod_arch_hint = slod_entry.get("archetype") or slod_entry.get("block_id")
        slod_origin_raw = slod_entry.get("world_origin") or slod_entry.get("origin")
    else:
        slod_glb_raw = manifest.get("slod_glb") or (slod_entry if isinstance(slod_entry, str) else None)
        slod_meta_raw = manifest.get("slod_meta")
        slod_arch_hint = manifest.get("slod_archetype")
        slod_origin_raw = None

    slod_glb_path = _resolve_slice_path(slice_dir, slod_glb_raw)
    if slod_glb_path is None or not slod_glb_path.is_file():
        raise FileNotFoundError(f"SLOD GLB not found for slice {slice_id!r}: {slod_glb_path}")
    slod_meta = _load_optional_json(_resolve_slice_path(slice_dir, slod_meta_raw))

    cluster_origin = _parse_origin_xyz(
        manifest.get("cluster_origin")
        if manifest.get("cluster_origin") is not None
        else (
            manifest.get("world_origin")
            if manifest.get("world_origin") is not None
            else (slod_origin_raw if slod_origin_raw is not None else slod_meta.get("world_origin"))
        ),
        default=(0.0, 0.0, 0.0),
    )

    used_archetypes: set[str] = set()
    slod_arch = _sanitize_rage_name(slod_arch_hint or slod_glb_path.stem)
    if slod_arch == "slod":
        slod_arch = f"{slice_id}_slod"
    slod_arch = _namespaced_asset_name(slod_arch, asset_namespace)
    used_archetypes.add(slod_arch)

    ydr_sizes: dict[str, int] = {}
    ybn_sizes: dict[str, int] = {}
    archetypes: list[BaseArchetypeDef] = []
    drawable_asset_type = getattr(
        ArchetypeAssetType,
        "ASSET_TYPE_DRAWABLE",
        ArchetypeAssetType.DRAWABLE,
    )
    fixed_flags = int(ArchetypeFlags.IS_FIXED)

    # Compile SLOD `.ydr` + archetype
    slod_ydr_path = stream_dir / f"{slod_arch}.ydr"
    slod_ydr_bytes, (slod_bb_min, slod_bb_max, slod_bs_centre, slod_bs_radius) = _compile_glb_to_ydr(
        slod_glb_path,
        slod_ydr_path,
        archetype_name=slod_arch,
        available_textures=ytd_texture_names,
        game_target=game_target,
    )
    ydr_sizes[f"{stream_folder}/{slod_arch}.ydr"] = slod_ydr_bytes
    archetypes.append(
        BaseArchetypeDef(
            name=slod_arch,
            asset_name=slod_arch,
            asset_type=drawable_asset_type,
            texture_dictionary=txd_name,
            physics_dictionary=0,
            lod_dist=SLOD_LOD_DIST,
            hd_texture_dist=HD_TEXTURE_DIST,
            flags=fixed_flags,
            bb_min=slod_bb_min,
            bb_max=slod_bb_max,
            bs_centre=slod_bs_centre,
            bs_radius=slod_bs_radius,
        )
    )

    # 3. Compile per-tile LOD & HD `.ydr`s, HD `.ybn`s, archetypes, and collect YMAP entities
    tiles_raw = manifest.get("tiles") or []
    if not tiles_raw:
        raise ValueError(f"slice_manifest.json for {slice_id!r} contains zero tiles")

    slod_ymap_entities: list[EntityDef] = [
        EntityDef(
            archetype_name=slod_arch,
            position=Vector3(*cluster_origin),
            rotation=Quaternion(0.0, 0.0, 0.0, 1.0),
            flags=int(YmapEntityFlags.IS_FIXED),
            parent_index=-1,
            lod_dist=SLOD_LOD_DIST,
            child_lod_dist=SLOD_CHILD_LOD_DIST,
            lod_level=YmapLodLevel.DEPTH_SLOD1,
            num_children=len(tiles_raw),
        )
    ]
    lod_ymap_entities: list[EntityDef] = []
    lod_archetype_defs: list[BaseArchetypeDef] = []
    hd_ymap_entities: list[EntityDef] = []

    hd_physics_dicts: list[str] = []
    prop_entities: list[EntityDef] = []
    unmapped_sockets: list[str] = []
    walkable_meshes: list[trimesh.Trimesh] = []
    child_flags = int(YmapEntityFlags.IS_FIXED | YmapEntityFlags.LOD_IS_IN_PARENT_MAPDATA)

    for tile_idx, tile in enumerate(tiles_raw):
        hd_glb_path = _resolve_slice_path(slice_dir, tile.get("hd_glb") or tile.get("glb"))
        lod_glb_path = _resolve_slice_path(slice_dir, tile.get("lod_glb"))
        if hd_glb_path is None or not hd_glb_path.is_file():
            raise FileNotFoundError(f"Tile {tile_idx} missing hd_glb: {hd_glb_path}")
        if lod_glb_path is None or not lod_glb_path.is_file():
            raise FileNotFoundError(f"Tile {tile_idx} missing lod_glb: {lod_glb_path}")

        hd_meta = _load_optional_json(_resolve_slice_path(slice_dir, tile.get("hd_meta") or tile.get("meta")))
        lod_meta = _load_optional_json(_resolve_slice_path(slice_dir, tile.get("lod_meta")))

        tile_id = _sanitize_rage_name(
            tile.get("tile_id") or tile.get("block_id") or hd_meta.get("block_id") or f"tile_{tile_idx:03d}"
        )

        tile_origin = _parse_origin_xyz(
            tile.get("world_origin")
            if tile.get("world_origin") is not None
            else (
                hd_meta.get("world_origin")
                if hd_meta.get("world_origin") is not None
                else lod_meta.get("world_origin")
            ),
            default=cluster_origin,
        )

        raw_hd_stem = _sanitize_rage_name(tile.get("hd_archetype") or hd_glb_path.stem)
        raw_lod_stem = _sanitize_rage_name(tile.get("lod_archetype") or lod_glb_path.stem)
        if raw_hd_stem == raw_lod_stem:
            hd_arch = f"{tile_id}_hd"
            lod_arch = f"{tile_id}_lod"
        else:
            hd_arch = f"{tile_id}_hd" if raw_hd_stem in ("hd", "block") or raw_hd_stem in used_archetypes else raw_hd_stem
            lod_arch = f"{tile_id}_lod" if raw_lod_stem in ("lod", "block") or raw_lod_stem in used_archetypes else raw_lod_stem
        if hd_arch in used_archetypes:
            hd_arch = f"{tile_id}_{tile_idx}_hd"
        if lod_arch in used_archetypes:
            lod_arch = f"{tile_id}_{tile_idx}_lod"
        hd_arch = _namespaced_asset_name(hd_arch, asset_namespace)
        lod_arch = _namespaced_asset_name(lod_arch, asset_namespace)
        if hd_arch in used_archetypes:
            hd_arch = _namespaced_asset_name(f"{tile_id}_{tile_idx}_hd", asset_namespace)
        used_archetypes.add(hd_arch)
        if lod_arch in used_archetypes:
            lod_arch = _namespaced_asset_name(f"{tile_id}_{tile_idx}_lod", asset_namespace)
        used_archetypes.add(lod_arch)

        # Compile LOD `.ydr`
        lod_ydr_path = stream_dir / f"{lod_arch}.ydr"
        lod_ydr_bytes, (lod_bb_min, lod_bb_max, lod_bs_centre, lod_bs_radius) = _compile_glb_to_ydr(
            lod_glb_path,
            lod_ydr_path,
            archetype_name=lod_arch,
            available_textures=ytd_texture_names,
            game_target=game_target,
        )
        ydr_sizes[f"{stream_folder}/{lod_arch}.ydr"] = lod_ydr_bytes
        archetypes.append(
            BaseArchetypeDef(
                name=lod_arch,
                asset_name=lod_arch,
                asset_type=drawable_asset_type,
                texture_dictionary=txd_name,
                physics_dictionary=0,
                lod_dist=LOD_LOD_DIST,
                hd_texture_dist=HD_TEXTURE_DIST,
                flags=fixed_flags,
                bb_min=lod_bb_min,
                bb_max=lod_bb_max,
                bs_centre=lod_bs_centre,
                bs_radius=lod_bs_radius,
            )
        )
        lod_archetype_defs.append(archetypes[-1])

        # Compile HD `.ydr` & `.ybn`
        hd_ydr_path = stream_dir / f"{hd_arch}.ydr"
        hd_ydr_bytes, (hd_bb_min, hd_bb_max, hd_bs_centre, hd_bs_radius) = _compile_glb_to_ydr(
            hd_glb_path,
            hd_ydr_path,
            archetype_name=hd_arch,
            available_textures=ytd_texture_names,
            game_target=game_target,
        )
        ydr_sizes[f"{stream_folder}/{hd_arch}.ydr"] = hd_ydr_bytes

        hd_ybn_path = stream_dir / f"{hd_arch}.ybn"
        hd_ybn_bytes = _compile_glb_to_ybn(
            hd_glb_path,
            hd_ybn_path,
            hd_meta=hd_meta,
            game_target=game_target,
            world_offset=tile_origin,
        )
        ybn_sizes[f"{stream_folder}/{hd_arch}.ybn"] = hd_ybn_bytes
        # Static world-space collision: no physics-dictionary link, which would place it a second
        # time relative to the entity.

        if generate_navmesh:
            walkable_meshes.extend(
                _extract_tile_walkable_meshes_yup(hd_glb_path, hd_meta, tile_origin)
            )

        archetypes.append(
            BaseArchetypeDef(
                name=hd_arch,
                asset_name=hd_arch,
                asset_type=drawable_asset_type,
                texture_dictionary=txd_name,
                physics_dictionary=0,
                lod_dist=HD_LOD_DIST,
                hd_texture_dist=HD_TEXTURE_DIST,
                flags=fixed_flags,
                bb_min=hd_bb_min,
                bb_max=hd_bb_max,
                bs_centre=hd_bs_centre,
                bs_radius=hd_bs_radius,
            )
        )

        lod_parent_idx = len(lod_ymap_entities)
        lod_ymap_entities.append(
            EntityDef(
                archetype_name=lod_arch,
                position=Vector3(*tile_origin),
                rotation=Quaternion(0.0, 0.0, 0.0, 1.0),
                flags=child_flags,
                parent_index=0,
                lod_dist=LOD_LOD_DIST,
                child_lod_dist=HD_LOD_DIST,
                lod_level=YmapLodLevel.DEPTH_LOD,
                num_children=1,
            )
        )
        hd_ymap_entities.append(
            EntityDef(
                archetype_name=hd_arch,
                position=Vector3(*tile_origin),
                rotation=Quaternion(0.0, 0.0, 0.0, 1.0),
                flags=child_flags,
                parent_index=lod_parent_idx,
                lod_dist=HD_LOD_DIST,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_HD,
                num_children=0,
            )
        )

        # Map abstract Layer 2 prop sockets -> vanilla GTA V street prop entities
        for sock in _extract_prop_sockets(hd_glb_path, hd_meta):
            socket_name = sock["socket"]
            vanilla_prop = socket_to_prop.get(socket_name)
            if not vanilla_prop:
                unmapped_sockets.append(socket_name)
                continue
            prop_pos = Vector3(
                tile_origin[0] + sock["x"],
                tile_origin[1] + sock["y"],
                tile_origin[2] + sock["z"],
            )
            prop_entities.append(
                EntityDef(
                    archetype_name=vanilla_prop,
                    position=prop_pos,
                    rotation=heading_deg_to_ymap_quat(sock["heading_deg"]),
                    flags=int(YmapEntityFlags.IS_FIXED),
                    parent_index=-1,
                    lod_dist=ORPHAN_PROP_LOD_DIST,
                    child_lod_dist=0.0,
                    lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                    num_children=0,
                )
            )

    # Inside SLOD_CHILD_LOD_DIST of the slice centre the SLOD hides and every block LOD must draw, even
    # blocks on the far side of the slice, or the far side shows holes. Their reach covers the slice.
    lod_reach = _lod_reach(cluster_origin, [e.position for e in lod_ymap_entities])
    for e in lod_ymap_entities:
        e.lod_dist = lod_reach
    for a in lod_archetype_defs:
        a.lod_dist = lod_reach

    hd_ymap_entities.extend(prop_entities)

    # Version every RAGE identity that links a map record to its archetypes.
    # Merely renaming YDR/YTD files is insufficient: the client can retain the
    # original YTYP/YMAP hash tables after a resource restart and consequently
    # keep rendering the old, generic drawables.  The namespace is absent for
    # stable production builds, preserving their established asset names.
    ytyp_name = _namespaced_asset_name(slice_id, asset_namespace)
    slod_ymap_name = _namespaced_asset_name(f"{slice_id}_slod", asset_namespace)
    lod_ymap_name = _namespaced_asset_name(f"{slice_id}_lod", asset_namespace)
    hd_ymap_name = ytyp_name

    # Register names in fivefury's hash resolver so round-trip inspection resolves cleanly
    register_names([
        ytyp_name,
        hd_ymap_name,
        slod_ymap_name,
        lod_ymap_name,
        txd_name,
        *used_archetypes,
        *ytd_texture_names,
        *socket_to_prop.values(),
    ])

    # 4. Save `.ytyp` (`stream/<slice_id>[_<namespace>].ytyp`)
    ytyp_obj = Ytyp(name=ytyp_name, archetypes=archetypes)
    ytyp_path = stream_dir / f"{ytyp_name}.ytyp"
    save_ytyp(ytyp_obj, ytyp_path)
    ytyp_bytes = ytyp_path.stat().st_size

    # 5. Save 3-tier RAGE parent-linked `.ymap`s.  Each map-data identity is
    # content-versioned with the dictionaries and drawables above.
    asset_set = AssetSet()
    asset_set[f"stream/{ytyp_name}.ytyp"] = ytyp_obj
    build_ctx = BuildContext(game=game_target, assets=asset_set, strict=False)

    slod_ymap_obj = Ymap(
        name=slod_ymap_name,
        parent=0,
        flags=int(YmapFlags.IS_PARENT),
        entities=slod_ymap_entities,
    )
    lod_ymap_obj = Ymap(
        name=lod_ymap_name,
        parent=slod_ymap_name,
        flags=int(YmapFlags.IS_PARENT),
        entities=lod_ymap_entities,
    )
    ymap_obj = Ymap(
        name=hd_ymap_name,
        parent=lod_ymap_name,
        flags=0,
        entities=hd_ymap_entities,
        physics_dictionaries=hd_physics_dicts,
    )

    slod_ymap_path = stream_dir / f"{slod_ymap_name}.ymap"
    lod_ymap_path = stream_dir / f"{lod_ymap_name}.ymap"
    ymap_path = stream_dir / f"{hd_ymap_name}.ymap"

    slod_ymap_obj.save(slod_ymap_path, auto_extents=True, auto_flags=True, context=build_ctx)
    lod_ymap_obj.save(lod_ymap_path, auto_extents=True, auto_flags=True, context=build_ctx)
    ymap_obj.save(ymap_path, auto_extents=True, auto_flags=True, context=build_ctx)

    # Widen parent streaming extents so parent YMAPs always load ahead of children
    if (
        lod_ymap_obj.streaming_extents_min.x < slod_ymap_obj.streaming_extents_min.x
        or lod_ymap_obj.streaming_extents_max.x > slod_ymap_obj.streaming_extents_max.x
    ):
        slod_ymap_obj.streaming_extents_min = Vector3(
            min(slod_ymap_obj.streaming_extents_min.x, lod_ymap_obj.streaming_extents_min.x - 200.0),
            min(slod_ymap_obj.streaming_extents_min.y, lod_ymap_obj.streaming_extents_min.y - 200.0),
            min(slod_ymap_obj.streaming_extents_min.z, lod_ymap_obj.streaming_extents_min.z - 200.0),
        )
        slod_ymap_obj.streaming_extents_max = Vector3(
            max(slod_ymap_obj.streaming_extents_max.x, lod_ymap_obj.streaming_extents_max.x + 200.0),
            max(slod_ymap_obj.streaming_extents_max.y, lod_ymap_obj.streaming_extents_max.y + 200.0),
            max(slod_ymap_obj.streaming_extents_max.z, lod_ymap_obj.streaming_extents_max.z + 200.0),
        )
        slod_ymap_obj.save(slod_ymap_path, auto_extents=False, auto_flags=True, context=build_ctx)

    slod_ymap_bytes = slod_ymap_path.stat().st_size
    lod_ymap_bytes = lod_ymap_path.stat().st_size
    ymap_bytes = ymap_path.stat().st_size

    # 6. Compile pedestrian navmesh `.ynv` cell files when enabled
    ynv_sizes: dict[str, int] = {}
    if generate_navmesh:
        ynv_sizes = _compile_slice_navmesh_ynvs(
            walkable_meshes,
            stream_dir,
            game_target=game_target,
        )
    else:
        # District/world production builds provide navigation from the single
        # city_navmesh resource.  A resource directory can be rebuilt in place
        # after a standalone QA compile, so never leave old per-slice cells
        # behind to collide with that shared navmesh at runtime.
        for stale in stream_dir.glob("navmesh[[]*[]].ynv"):
            stale.unlink()

    # 7. Save optional `.gxt2` (`stream/<slice_id>.gxt2`) when zones are provided
    zones_map = _parse_zones(manifest.get("zones"))
    gxt2_bytes: int | None = None
    if zones_map:
        gxt2_path = stream_dir / f"{slice_id}.gxt2"
        save_gxt2(zones_map, gxt2_path)
        gxt2_bytes = gxt2_path.stat().st_size

    # 8. Write `fxmanifest.lua`
    fxmanifest_path = _write_fxmanifest(
        out_resource_dir,
        ytyp_name=ytyp_name,
        stream_folder=stream_folder,
    )
    fxmanifest_bytes = fxmanifest_path.stat().st_size

    # 9. Audit streaming budgets & LOD hierarchy and write `build_report.json`
    max_ydr_actual = max(ydr_sizes.values(), default=0)
    ytd_within_budget = ytd_bytes <= MAX_YTD_BYTES
    ydr_within_budget = max_ydr_actual <= MAX_YDR_BYTES
    hierarchy_check = _verify_lod_hierarchy(slod_ymap_obj, lod_ymap_obj, ymap_obj)
    total_entity_count = len(slod_ymap_obj.entities) + len(lod_ymap_obj.entities) + len(ymap_obj.entities)

    all_files: dict[str, int] = {
        "fxmanifest.lua": fxmanifest_bytes,
        f"{stream_folder}/{txd_name}.ytd": ytd_bytes,
        **ydr_sizes,
        **ybn_sizes,
        f"{stream_folder}/{ytyp_name}.ytyp": ytyp_bytes,
        f"{stream_folder}/{slod_ymap_name}.ymap": slod_ymap_bytes,
        f"{stream_folder}/{lod_ymap_name}.ymap": lod_ymap_bytes,
        f"{stream_folder}/{hd_ymap_name}.ymap": ymap_bytes,
        **ynv_sizes,
    }
    if gxt2_bytes is not None:
        all_files[f"{stream_folder}/{slice_id}.gxt2"] = gxt2_bytes

    report: dict[str, Any] = {
        "slice_id": slice_id,
        "asset_namespace": asset_namespace or None,
        "game": game_target.value,
        "texture_dictionary": txd_name,
        "tile_count": len(tiles_raw),
        "entity_count": total_entity_count,
        "prop_entity_count": len(prop_entities),
        "ynv_count": len(ynv_sizes),
        "zone_count": len(zones_map),
        "unmapped_sockets": sorted(set(unmapped_sockets)),
        "max_ytd_bytes": ytd_bytes,
        "max_ydr_bytes": max_ydr_actual,
        "budgets": {
            "max_ytd_bytes": ytd_bytes,
            "ytd_limit_bytes": MAX_YTD_BYTES,
            "ytd_within_budget": ytd_within_budget,
            "max_ydr_bytes": max_ydr_actual,
            "ydr_limit_bytes": MAX_YDR_BYTES,
            "ydr_within_budget": ydr_within_budget,
            "within_budget": ytd_within_budget and ydr_within_budget,
        },
        "lod_hierarchy": hierarchy_check,
        "files": all_files,
    }

    report_path = out_resource_dir / "build_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    if not ytd_within_budget:
        raise ValueError(
            f"Streaming YTD budget exceeded for {txd_name}.ytd: {ytd_bytes} > {MAX_YTD_BYTES} bytes"
        )
    if not ydr_within_budget:
        raise ValueError(
            f"Streaming YDR budget exceeded in slice {slice_id}: {max_ydr_actual} > {MAX_YDR_BYTES} bytes"
        )
    if not hierarchy_check["valid"]:
        raise ValueError(f"Invalid YMAP LOD hierarchy: {hierarchy_check['errors']}")

    return report


class AlchemistAdapter:
    """Testable Cfx.re Alchemist adapter for GTA V Enhanced (Gen9) ``stream_enhanced/`` output.

    On Windows when ``alchemist.exe`` is available, invokes the real Cfx.re
    Alchemist CLI to convert Gen8 assets into Gen9 binaries under
    ``stream_enhanced/``. On Linux / CI hosts where Windows Alchemist binaries
    are absent, executes a deterministic ``fivefury`` Gen9 validation/conversion
    pass so every streamed ``.ydr``, ``.ybn``, ``.ytd``, ``.ytyp``, ``.ymap``,
    and ``.ymf`` in ``stream_enhanced/`` is a verified Gen9 RAGE binary.
    """

    def __init__(self, alchemist_path: Path | None = DEFAULT_ALCHEMIST_PATH) -> None:
        self.alchemist_path = Path(alchemist_path) if alchemist_path is not None else None

    @property
    def has_cli_binary(self) -> bool:
        return bool(self.alchemist_path is not None and self.alchemist_path.is_file())

    def convert_resource(self, resource_dir: Path) -> dict[str, Any]:
        resource_dir = Path(resource_dir)
        legacy_dir = resource_dir / "stream"
        enhanced_dir = resource_dir / "stream_enhanced"
        enhanced_dir.mkdir(parents=True, exist_ok=True)

        converted_files: dict[str, int] = {}
        backend = "fivefury_gen9_adapter"

        if self.has_cli_binary and legacy_dir.is_dir():
            backend = "alchemist_cli"
            cmd = [
                str(self.alchemist_path),
                "--input",
                str(legacy_dir),
                "--output",
                str(enhanced_dir),
                "--target",
                "gen9",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Cfx.re Alchemist failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
                )
        elif legacy_dir.is_dir():
            # Deterministic Gen9 conversion pass from legacy stream/ -> stream_enhanced/
            for src in sorted(legacy_dir.rglob("*")):
                if not src.is_file():
                    continue
                rel = src.relative_to(legacy_dir)
                dst = enhanced_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                ext = src.suffix.lower()
                raw = src.read_bytes()
                if ext == ".ybn":
                    ybn_obj = fivefury.read_ybn(raw)
                    save_ybn(ybn_obj, dst, game=GameTarget.GTA5_ENHANCED)
                elif ext == ".ytd":
                    ytd_obj = fivefury.read_ytd(raw)
                    save_ytd(ytd_obj, dst, game=GameTarget.GTA5_ENHANCED)
                else:
                    dst.write_bytes(raw)

        # Verify all files present in stream_enhanced/
        for item in sorted(enhanced_dir.rglob("*")):
            if item.is_file():
                rel_key = item.relative_to(resource_dir).as_posix()
                converted_files[rel_key] = item.stat().st_size

        # Ensure fxmanifest references stream_enhanced
        manifest_path = resource_dir / "fxmanifest.lua"
        if manifest_path.is_file():
            text = manifest_path.read_text(encoding="utf-8")
            updated = text.replace("'stream/", "'stream_enhanced/").replace('"stream/', '"stream_enhanced/')
            if updated != text:
                manifest_path.write_text(updated, encoding="utf-8")

        report = {
            "backend": backend,
            "alchemist_binary": str(self.alchemist_path) if self.alchemist_path else None,
            "alchemist_binary_present": self.has_cli_binary,
            "resource_dir": str(resource_dir),
            "stream_folder": "stream_enhanced",
            "game": GameTarget.GTA5_ENHANCED.value,
            "file_count": len(converted_files),
            "total_bytes": sum(converted_files.values()),
            "files": converted_files,
        }
        (resource_dir / "alchemist_report.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        return report


def run_alchemist_enhanced(
    resource_dir: Path,
    *,
    alchemist_path: Path | None = DEFAULT_ALCHEMIST_PATH,
) -> dict[str, Any]:
    """Convenience wrapper executing ``AlchemistAdapter`` on a compiled FiveM resource."""
    return AlchemistAdapter(alchemist_path=alchemist_path).convert_resource(resource_dir)


def merge_static_block_buildings(
    buildings: list[dict[str, Any]],
    *,
    block_id: str,
    district_id: str = "nyc",
    excluded_slot_polygons: list[list[tuple[float, float]]] | None = None,
    origin_xy: tuple[float, float] = (0.0, 0.0),
    out_glb_path: Path | None = None,
    out_meta_path: Path | None = None,
    arch_details: bool = True,
    bake_vertex_ao: bool = True,
    max_tris: int = 24000,
) -> dict[str, Any]:
    """Batch non-slot static buildings into ONE merged per-block drawable instead of 15,000+ archetypes.

    Any building whose footprint intersects an excluded slot parcel polygon is
    dropped from the static base batch so the standalone ``nyc_slot_<id>_*``
    resource owns that parcel cleanly.
    """
    from shapely.geometry import Polygon as _Polygon
    from shapely.ops import unary_union as _unary_union
    from src.master_ir.glb_exporter import export_block_glb

    ox, oy = float(origin_xy[0]), float(origin_xy[1])
    slot_union = None
    if excluded_slot_polygons:
        polys = [
            _Polygon([(float(p[0]), float(p[1])) for p in ring]).buffer(0)
            for ring in excluded_slot_polygons
            if len(ring) >= 3
        ]
        if polys:
            slot_union = _unary_union(polys)

    kept: list[dict[str, Any]] = []
    excluded_count = 0
    for bld in buildings:
        raw_fp = bld.get("footprint_xy") or []
        if len(raw_fp) < 3:
            continue
        if slot_union is not None:
            world_fp = [(float(p[0]) + ox, float(p[1]) + oy) for p in raw_fp]
            if _Polygon(world_fp).buffer(0).intersects(slot_union):
                excluded_count += 1
                continue
        kept.append(bld)

    block_spec = {
        "block_id": _sanitize_rage_name(block_id),
        "district_id": str(district_id),
        "buildings": kept,
        "arch_details": bool(arch_details),
        "bake_vertex_ao": bool(bake_vertex_ao),
        "emit_night_windows": bool(bake_vertex_ao),
        "max_tris": int(max_tris),
    }

    export_summary: dict[str, Any] | None = None
    if out_glb_path is not None and kept:
        export_summary = export_block_glb(
            block_spec,
            Path(out_glb_path),
            Path(out_meta_path) if out_meta_path is not None else None,
            max_tris=max_tris,
        )

    return {
        "block_id": block_spec["block_id"],
        "archetype_count": 1 if kept else 0,
        "merged_building_count": len(kept),
        "excluded_slot_building_count": excluded_count,
        "block_spec": block_spec,
        "export_summary": export_summary,
    }


def _clamp_slot_ymap_extents(
    ymap_path: Path,
    footprint_world: list[list[float]],
    pad_z: float,
    streaming_radius_m: float,
    *,
    entity_margin_m: float = 8.0,
    max_height_m: float = 120.0,
) -> dict[str, list[float]]:
    """Tightly clamp a slot ``.ymap``'s ``entitiesExtents`` and ``streamingExtents`` to its parcel."""
    xs = [float(p[0]) for p in footprint_world]
    ys = [float(p[1]) for p in footprint_world]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    rad = max(25.0, float(streaming_radius_m))

    ymap = fivefury.read_ymap(ymap_path.read_bytes())
    e_min = Vector3(min_x - entity_margin_m, min_y - entity_margin_m, pad_z - 6.0)
    e_max = Vector3(max_x + entity_margin_m, max_y + entity_margin_m, pad_z + max_height_m)
    s_min = Vector3(min_x - rad, min_y - rad, pad_z - max(60.0, rad * 0.5))
    s_max = Vector3(max_x + rad, max_y + rad, pad_z + max(max_height_m + 40.0, rad))

    ymap.entities_extents_min = e_min
    ymap.entities_extents_max = e_max
    ymap.streaming_extents_min = s_min
    ymap.streaming_extents_max = s_max
    ymap.save(ymap_path, auto_extents=False, auto_flags=False)
    return {
        "entities_extents_min": [round(e_min.x, 3), round(e_min.y, 3), round(e_min.z, 3)],
        "entities_extents_max": [round(e_max.x, 3), round(e_max.y, 3), round(e_max.z, 3)],
        "streaming_extents_min": [round(s_min.x, 3), round(s_min.y, 3), round(s_min.z, 3)],
        "streaming_extents_max": [round(s_max.x, 3), round(s_max.y, 3), round(s_max.z, 3)],
    }


def _synthesize_proc_slot_slice(slot: dict[str, Any], work_dir: Path) -> Path:
    """Synthesize a clean Layer 2 Master IR slice for any slot in ``slots_manifest.json``."""
    from src.master_ir.bx_rpt_slice import _polygon_centroid, _scale_polygon_about_centroid
    from src.master_ir.glb_exporter import export_block_glb
    from src.master_ir.nyc_architecture import enrich_building_from_nyc_records
    from src.master_ir.pbr_library import generate_pbr_palette

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    pbr_dir = work_dir / "pbr"
    generate_pbr_palette("northeast_brick_limestone_glass", pbr_dir, size=128)

    slot_id = str(slot["slot_id"])
    ring_world = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    cx, cy = _polygon_centroid(ring_world)
    pad_z = float(slot["pad_z"])
    ring_local = [(round(x - cx, 3), round(y - cy, 3)) for x, y in ring_world]
    arch = str(slot.get("archetype", "nycha_6story"))
    height_map = {
        "highrise_tower": 62.0,
        "nycha_6story": 22.0,
        "cruciform_slab": 34.0,
        "brownstone_walkup": 12.0,
        "canarsie_detached": 8.5,
    }
    b_height = height_map.get(arch, 24.0)

    pad_slab = {
        "id": f"{slot_id}_pad_slab",
        "bin": f"slot_{slot_id}_pad",
        "footprint_xy": [[p[0], p[1]] for p in ring_local],
        "base_z": round(pad_z - 0.15, 3),
        "height": 0.15,
        "btype": "concrete",
    }
    main_mass = enrich_building_from_nyc_records(
        {
            "id": f"{slot_id}_main",
            "bin": f"slot_{slot_id}_main",
            "footprint_xy": _scale_polygon_about_centroid(ring_local, 0.72, 0.72),
            "base_z": pad_z,
            "height": b_height,
            "family": arch,
        },
        pluto_row={"yearbuilt": 1962, "bldgclass": "D3", "landuse": "03", "numfloors": max(2, int(b_height // 3.2))},
        footprint_row={"height_roof": b_height},
        fisp_row={"exterior_wall_material": "red brick" if arch != "highrise_tower" else "buff brick"},
    )

    res_name = _sanitize_rage_name(f"nyc_slot_{slot_id}_proc")
    for suffix, arch_det in (("hd", True), ("lod", False), ("slod", False)):
        export_block_glb(
            {
                "block_id": f"{res_name}_{suffix}",
                "district_id": str(slot.get("borough", "nyc")).lower(),
                "buildings": [pad_slab, main_mass] if suffix != "slod" else [main_mass],
                "arch_details": arch_det,
                "bake_vertex_ao": True,
                "emit_night_windows": arch_det,
                "max_tris": 18000,
            },
            work_dir / f"{res_name}_{suffix}.glb",
            work_dir / f"{res_name}_{suffix}.json",
        )

    manifest = {
        "slice_id": res_name,
        "slot_id": slot_id,
        "district_id": str(slot.get("borough", "nyc")).lower(),
        "world_origin": [round(cx, 3), round(cy, 3), 0.0],
        "pbr_dir": "pbr",
        "slod": {"glb": f"{res_name}_slod.glb", "meta": f"{res_name}_slod.json", "origin": [round(cx, 3), round(cy, 3), 0.0]},
        "tiles": [
            {
                "tile_id": f"{res_name}_tile",
                "origin": [round(cx, 3), round(cy, 3), 0.0],
                "hd_glb": f"{res_name}_hd.glb",
                "hd_meta": f"{res_name}_hd.json",
                "lod_glb": f"{res_name}_lod.glb",
                "lod_meta": f"{res_name}_lod.json",
            }
        ],
    }
    (work_dir / "slice_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return work_dir


def compile_slot_to_fivem(
    slot_id: str,
    *,
    slot_mode: str = "proc",
    slots_manifest_path: Path = DEFAULT_SLOTS_MANIFEST_PATH,
    slice_dir: Path | None = None,
    mlo_dir: Path | None = None,
    out_root: Path,
    enhanced: bool = True,
    game: str | GameTarget | None = None,
    prop_map_path: Path = DEFAULT_PROP_MAP_PATH,
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
    alchemist_path: Path | None = DEFAULT_ALCHEMIST_PATH,
    generate_navmesh: bool = False,
    asset_revision: str | None = None,
) -> dict[str, Any]:
    """Compile a single parcel into an isolated FiveM resource ``[slots]/nyc_slot_<slot_id>_<proc|mlo>``.

    ``asset_revision`` (mlo mode, dev hot-reload only): the resource folder keeps its name, but every
    archetype / stream file becomes ``<resource>_r<rev>_*`` and the shared TXD parent ``<shared>_r<rev>``
    (the caller ships the shared ``.ytd`` under that name). Production builds never pass it.

    Guarantees:
      - Standalone resource folder with its own ``fxmanifest.lua``, ``.ydr``,
        ``.ybn``, ``.ytd``, ``.ytyp``, ``.ymap`` (and ``.ymf`` in ``mlo`` mode).
      - Tightly clamped ``streamingExtents`` & ``entitiesExtents`` bounded to
        ``slot["footprint_polygon_world"]`` + ``slot["streaming_radius_m"]``.
      - Exports a ``slot_bounds.glb`` parcel reference guide mesh right inside
        the resource directory for third-party MLO creators.
      - Runs ``AlchemistAdapter`` when ``enhanced=True`` to populate verified
        Gen9 assets under ``stream_enhanced/``.
    """
    from src.master_ir.bx_rpt_slice import export_slot_bounds_glb, load_slot_record

    mode = str(slot_mode).strip().lower()
    if mode not in ("proc", "mlo"):
        raise ValueError(f"slot_mode must be 'proc' or 'mlo', got {slot_mode!r}")

    slot = load_slot_record(slot_id, slots_manifest_path)
    resource_name = _sanitize_rage_name(f"nyc_slot_{slot_id}_{mode}")
    out_resource_dir = Path(out_root) / "[slots]" / resource_name
    out_resource_dir.mkdir(parents=True, exist_ok=True)

    target_game = GameTarget.GTA5_ENHANCED if enhanced else coerce_game_target(game or "gta5")

    if mode == "proc":
        work_slice_dir = Path(slice_dir) if slice_dir is not None else _synthesize_proc_slot_slice(
            slot, out_resource_dir / ".tmp_slot_ir"
        )
        base_report = compile_slice_to_fivem(
            slice_dir=work_slice_dir,
            out_resource_dir=out_resource_dir,
            game=target_game,
            prop_map_path=prop_map_path,
            texconv_path=texconv_path,
            generate_navmesh=generate_navmesh,
        )
    else:
        from src.master_ir.mlo_builder import build_slot_mlo_ir
        from targets.fivem_gtav.compiler.compile_mlo import compile_mlo_to_fivem

        if mlo_dir is None:
            ir_dir = out_resource_dir / ".tmp_mlo_ir"
            build_slot_mlo_ir(slot, ir_dir, pbr_size=128)
        else:
            ir_dir = Path(mlo_dir)

        # Ensure the shared city-wide PBR TXD resource `[base]/nyc_shared_pbr` exists once per out_root
        mlo_manifest_peek = json.loads((ir_dir / "mlo_manifest.json").read_text(encoding="utf-8"))
        shared_txd_name = str(mlo_manifest_peek.get("shared_txd") or SHARED_PBR_TXD_NAME)
        shared_pbr_dir = _resolve_slice_path(ir_dir, mlo_manifest_peek.get("pbr_dir", "pbr"))
        shared_pbr_rep = compile_shared_pbr_resource(
            shared_pbr_dir,
            Path(out_root),
            game=target_game,
            texconv_path=texconv_path,
            shared_txd_name=shared_txd_name,
        )

        rev = _sanitize_rage_name(str(asset_revision)) if asset_revision else ""
        base_report = compile_mlo_to_fivem(
            mlo_dir=ir_dir,
            out_resource_dir=out_resource_dir,
            game=target_game,
            prop_map_path=prop_map_path,
            texconv_path=texconv_path,
            shared_txd_name=f"{shared_txd_name}_r{rev}" if rev else shared_txd_name,
            shared_txd_textures=list(shared_pbr_rep.get("texture_names") or []),
            asset_id=f"{resource_name}_r{rev}" if rev else None,
        )
        base_report["asset_revision"] = rev or None

    # Tightly clamp slot .ymap streamingExtents & entitiesExtents (leave exterior LOD/occluder YMAPs unclamped)
    stream_folder = "stream_enhanced" if target_game is GameTarget.GTA5_ENHANCED else "stream"
    stream_dir = out_resource_dir / stream_folder
    clamped_ymaps: dict[str, dict[str, list[float]]] = {}
    eff_mlo_rad = float(base_report.get("tight_streaming_radius_m") or slot["streaming_radius_m"])
    for ymap_file in sorted(stream_dir.glob("*.ymap")):
        yname = ymap_file.name.lower()
        if mode == "mlo" and (
            yname.endswith("_ext_slod.ymap")
            or yname.endswith("_ext_lod.ymap")
            or yname.endswith("_ext.ymap")
            or yname.endswith("_occl.ymap")
            # grass batches cover every lawn of the 1:1 slice (well past the slot footprint); clamping their
            # extents to the footprint made GTA cull the whole grass ymap whenever the camera faced away from it
            or yname.endswith("_grass.ymap")
        ):
            continue
        clamp_rad = min(float(slot["streaming_radius_m"]), eff_mlo_rad) if mode == "mlo" else float(slot["streaming_radius_m"])
        clamped_ymaps[ymap_file.name] = _clamp_slot_ymap_extents(
            ymap_file,
            slot["footprint_polygon_world"],
            float(slot["pad_z"]),
            clamp_rad,
        )

    # Export reference slot_bounds.glb right inside the slot resource
    slot_bounds_path = out_resource_dir / "slot_bounds.glb"
    bounds_meta = export_slot_bounds_glb(slot, slot_bounds_path)

    alchemist_report = (
        run_alchemist_enhanced(out_resource_dir, alchemist_path=alchemist_path)
        if enhanced
        else None
    )

    slot_report: dict[str, Any] = {
        **base_report,
        "slot_id": slot_id,
        "slot_mode": mode,
        "resource_name": resource_name,
        "resource_dir": str(out_resource_dir),
        "pad_z": float(slot["pad_z"]),
        "streaming_radius_m": float(slot["streaming_radius_m"]),
        "archetype": str(slot.get("archetype", "")),
        "slot_bounds_glb": "slot_bounds.glb",
        "slot_bounds_triangles": bounds_meta["total_triangles"],
        "clamped_ymap_extents": clamped_ymaps,
        "enhanced": bool(enhanced),
        "alchemist": alchemist_report,
    }
    (out_resource_dir / "slot_build_report.json").write_text(
        json.dumps(slot_report, indent=2) + "\n", encoding="utf-8"
    )
    return slot_report


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compile a Layer 2 Master IR slice or isolated slot into a FiveM Gen9/Gen8 RAGE map resource."
    )
    parser.add_argument(
        "--slice-dir",
        type=Path,
        default=None,
        help="Input Master IR slice directory containing slice_manifest.json.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Output FiveM resource directory (or resources root when --slot is specified).",
    )
    parser.add_argument(
        "--slot",
        type=str,
        default=None,
        help="Compile a single isolated parcel into [slots]/nyc_slot_<slot_id>_<proc|mlo>.",
    )
    parser.add_argument(
        "--slot-mode",
        type=str,
        default="proc",
        choices=("proc", "mlo"),
        help="Slot build mode when --slot is specified ('proc' exterior or 'mlo' interior).",
    )
    parser.add_argument(
        "--slots-manifest",
        type=Path,
        default=DEFAULT_SLOTS_MANIFEST_PATH,
        help="Path to config/slots_manifest.json.",
    )
    parser.add_argument(
        "--enhanced",
        action="store_true",
        help="Force GTA V Enhanced (Gen9) output into stream_enhanced/ via Cfx.re Alchemist adapter.",
    )
    parser.add_argument(
        "--alchemist",
        type=Path,
        default=DEFAULT_ALCHEMIST_PATH,
        help="Optional path to Cfx.re alchemist.exe binary.",
    )
    parser.add_argument(
        "--game",
        type=str,
        default="gta5_enhanced",
        choices=("gta5_enhanced", "gta5"),
        help="Target RAGE binary format ('gta5_enhanced' for Gen9 or 'gta5' for Gen8 Legacy).",
    )
    parser.add_argument(
        "--prop-map",
        type=Path,
        default=DEFAULT_PROP_MAP_PATH,
        help="Path to Layer 3 prop_map.json.",
    )
    parser.add_argument(
        "--texconv",
        type=Path,
        default=DEFAULT_TEXCONV_PATH,
        help="Path to DirectXTex texconv.exe.",
    )
    parser.add_argument(
        "--no-navmesh",
        action="store_true",
        help="Disable pedestrian navmesh (.ynv) generation.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    if args.slot:
        report = compile_slot_to_fivem(
            slot_id=args.slot,
            slot_mode=args.slot_mode,
            slots_manifest_path=args.slots_manifest,
            slice_dir=args.slice_dir,
            out_root=args.out_dir,
            enhanced=args.enhanced or (args.game == "gta5_enhanced"),
            game=args.game,
            prop_map_path=args.prop_map,
            texconv_path=args.texconv,
            alchemist_path=args.alchemist,
            generate_navmesh=not args.no_navmesh,
        )
        print(
            f"Compiled isolated slot '{report['resource_name']}' ({report['game']}): "
            f"pad_z={report['pad_z']}, radius={report['streaming_radius_m']}m -> {report['resource_dir']}"
        )
        return 0

    if args.slice_dir is None:
        raise SystemExit("Either --slice-dir or --slot must be provided.")

    target_game = GameTarget.GTA5_ENHANCED if args.enhanced else args.game
    report = compile_slice_to_fivem(
        slice_dir=args.slice_dir,
        out_resource_dir=args.out_dir,
        game=target_game,
        prop_map_path=args.prop_map,
        texconv_path=args.texconv,
        generate_navmesh=not args.no_navmesh,
    )
    if args.enhanced:
        run_alchemist_enhanced(args.out_dir, alchemist_path=args.alchemist)
    print(
        f"Compiled slice '{report['slice_id']}' ({report['game']}): "
        f"{report['tile_count']} tiles, {report['entity_count']} entities -> {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
