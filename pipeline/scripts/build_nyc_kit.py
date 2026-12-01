#!/usr/bin/env python3
"""
NYC Architectural Kit-of-Parts Generator v3 (Real Scanned CC0 PBR + Sky HDRI)
- Downloads & caches real 1K photogrammetry textures (Diffuse + Normal + ARM) and
  an outdoor daylight sky HDRI from Poly Haven's public CC0 API into assets/textures_pbr/.
- Fixes all v2 geometry bugs (zero sill Z-fighting, flat recessed bow-bay glass panes,
  smooth monolithic cut brownstone, weathered burgundy bodega awning + TrueType lightbox sign).
- Exports 12 real-scale (1:1 meter, Y-up) .glb assets + HDRI Three.js r187 QA viewer.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import math
import shutil
import socketserver
import struct
import urllib.request
import webbrowser
import zlib
from pathlib import Path
from typing import Dict, List, Tuple

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

Vec3 = Tuple[float, float, float]
UV2 = Tuple[float, float]

POLYHAVEN_API = "https://api.polyhaven.com/files/{asset_id}"
USER_AGENT = "NYCMapKitBuilder/3.0 (https://github.com/aspernor/nyc-map)"

# Verified Poly Haven CC0 photogrammetry texture sets (1K JPG: Diffuse, nor_gl, arm)
POLYHAVEN_TEXTURES = [
    "red_brick",
    "plastered_wall",
    "concrete_slab_wall",
    "rusty_metal_04",
    "blue_metal_plate",
    "corrugated_iron",
    "wood_plank_wall",
    "asphalt_07",
]
POLYHAVEN_HDRI = "kloofendal_43d_clear_puresky"


# ---------------------------------------------------------------------------
# Poly Haven CC0 Downloader & Local Cache (assets/textures_pbr/)
# ---------------------------------------------------------------------------

def _http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.read()


def ensure_polyhaven_assets(cache_dir: Path, res: str = "1k") -> Tuple[Dict[str, Dict[str, bytes]], Path | None]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    loaded: Dict[str, Dict[str, bytes]] = {}

    print(f"\nChecking real CC0 photogrammetry PBR cache -> {cache_dir}")
    for asset_id in POLYHAVEN_TEXTURES:
        adir = cache_dir / asset_id
        adir.mkdir(parents=True, exist_ok=True)
        diff_p = adir / f"diff_{res}.jpg"
        nor_p = adir / f"nor_gl_{res}.jpg"
        arm_p = adir / f"arm_{res}.jpg"

        if not (diff_p.exists() and nor_p.exists() and arm_p.exists()):
            print(f"  [download] Poly Haven CC0 texture '{asset_id}' ({res})...")
            meta = json.loads(_http_get(POLYHAVEN_API.format(asset_id=asset_id)).decode("utf-8"))
            for api_key, out_p in (("Diffuse", diff_p), ("nor_gl", nor_p), ("arm", arm_p)):
                if out_p.exists():
                    continue
                if api_key not in meta:
                    raise RuntimeError(f"Poly Haven asset '{asset_id}' missing map '{api_key}'")
                res_block = meta[api_key].get(res) or meta[api_key].get("1k")
                fmt_block = res_block.get("jpg") or res_block.get("png")
                out_p.write_bytes(_http_get(fmt_block["url"]))

        loaded[asset_id] = {
            "albedo": diff_p.read_bytes(),
            "normal": nor_p.read_bytes(),
            "orm": arm_p.read_bytes(),
            "mime": "image/jpeg",
        }

    # Outdoor sky HDRI for realistic reflections in the Three.js studio
    hdr_path = cache_dir / f"{POLYHAVEN_HDRI}_{res}.hdr"
    if not hdr_path.exists():
        print(f"  [download] Poly Haven CC0 outdoor sky HDRI '{POLYHAVEN_HDRI}' ({res})...")
        meta = json.loads(_http_get(POLYHAVEN_API.format(asset_id=POLYHAVEN_HDRI)).decode("utf-8"))
        hdr_url = meta["hdri"][res]["hdr"]["url"]
        hdr_path.write_bytes(_http_get(hdr_url))

    print("  [ok] All 8 photogrammetry PBR texture sets + daylight sky HDRI ready.\n")
    return loaded, hdr_path


# ---------------------------------------------------------------------------
# Minimal PNG Encoder + Custom Graphic Textures (Bodega Sign, Awning, Glass)
# ---------------------------------------------------------------------------

def encode_png_rgb(w: int, h: int, rgb: bytearray) -> bytes:
    stride = w * 3
    raw = bytearray((stride + 1) * h)
    dst = 0
    for y in range(h):
        raw[dst] = 0
        src = y * stride
        raw[dst + 1 : dst + 1 + stride] = rgb[src : src + stride]
        dst += stride + 1

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + chunk(b"IEND", b"")
    )


def _clamp8(v: float) -> int:
    return 0 if v <= 0.0 else (255 if v >= 255.0 else int(v))


def _hash2(ix: int, iy: int, seed: int) -> float:
    n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF) / 16777215.0


def _build_bodega_sign_png(out_cache: Path) -> bytes:
    """High-res 1024x256 weathered backlit NYC deli signboard using TrueType fonts if Pillow is present."""
    sign_path = out_cache / "custom_bodega_sign_v3.png"
    if HAS_PIL:
        W, H = 1024, 256
        img = Image.new("RGB", (W, H), (222, 178, 36))
        draw = ImageDraw.Draw(img)

        # Classic NYC backlit acrylic bodega sign layout (aged amber-yellow top, deep navy bottom band, crimson frame)
        draw.rectangle([0, 0, W - 1, H - 1], fill=(138, 22, 22))
        draw.rectangle([14, 12, W - 15, H - 13], fill=(224, 182, 42))
        draw.rectangle([14, 168, W - 15, H - 13], fill=(20, 36, 72))
        draw.rectangle([14, 162, W - 15, 168], fill=(138, 22, 22))

        # Subtle fluorescent tube horizontal gradient & corner weathering
        px = img.load()
        for y in range(H):
            vy = y / float(H)
            tube_glow = 0.88 + 0.14 * math.sin(vy * math.pi)
            edge_y = 0.80 + 0.20 * min(1.0, min(y, H - 1 - y) / 28.0)
            for x in range(W):
                edge_x = 0.84 + 0.16 * min(1.0, min(x, W - 1 - x) / 36.0)
                grime = 0.94 + 0.08 * _hash2(x // 6, y // 6, 404)
                # Subtle acrylic rain streaks near top edge
                streak = 0.92 + 0.08 * _hash2(x // 10, 0, 505) if y < 60 else 1.0
                m = tube_glow * edge_y * edge_x * grime * streak
                r, g, b = px[x, y]
                px[x, y] = (_clamp8(r * m), _clamp8(g * m), _clamp8(b * m))

        def load_font(candidates: List[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
            for c in candidates:
                for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
                    p = Path(base) / c
                    if p.exists():
                        return ImageFont.truetype(str(p), size)
            return ImageFont.load_default()

        f_main = load_font(["impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"], 74)
        f_sub = load_font(["arialbd.ttf", "bahnschrift.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"], 31)
        f_addr = load_font(["arialbd.ttf", "DejaVuSans-Bold.ttf"], 24)

        # Address badge + bold deli header with crisp drop shadow
        draw.text((34, 24), "308 ST. NICHOLAS AVE", font=f_addr, fill=(48, 32, 18))
        draw.text((W - 148, 24), "OPEN 24/7", font=f_addr, fill=(138, 22, 22))

        title = "ST. NICHOLAS GOURMET DELI"
        tb = draw.textbbox((0, 0), title, font=f_main)
        tx = (W - (tb[2] - tb[0])) // 2
        ty = 64
        draw.text((tx + 4, ty + 4), title, font=f_main, fill=(36, 20, 14))
        draw.text((tx, ty), title, font=f_main, fill=(156, 22, 20))

        sub = "HOT & COLD HEROES  •  COFFEE  •  ATM  •  LOTTO  •  COLD BEER"
        sb = draw.textbbox((0, 0), sub, font=f_sub)
        sx = (W - (sb[2] - sb[0])) // 2
        draw.text((sx + 2, 192), sub, font=f_sub, fill=(8, 14, 28))
        draw.text((sx, 190), sub, font=f_sub, fill=(238, 234, 220))

        # Subtle metal frame mounting bolts
        for bx in (28, W // 2, W - 28):
            for by in (22, H - 22):
                draw.ellipse([bx - 3, by - 3, bx + 3, by + 3], fill=(55, 58, 62))

        img = img.filter(ImageFilter.GaussianBlur(radius=0.35))
        img.save(sign_path, format="PNG", optimize=True)
        return sign_path.read_bytes()

    # Fallback if Pillow is not installed
    print("  [tip] Install Pillow (`pip install pillow`) for razor-sharp TrueType bodega signage.")
    W, H = 512, 128
    rgb = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            border = x < 8 or x >= W - 8 or y < 8 or y >= H - 8
            band = y > 82 and not border
            r, g, b = (138, 22, 22) if border else ((20, 36, 72) if band else (218, 174, 38))
            i3 = (y * W + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = r, g, b
    return encode_png_rgb(W, H, rgb)


def _build_weathered_awning_png() -> bytes:
    """Muted, realistic weathered deep-burgundy NYC canvas awning with fine subtle pinstripes & rain dirt."""
    S = 256
    rgb = bytearray(S * S * 3)
    for y in range(S):
        vy = y / float(S)
        # Dirtier near top seam and front drip edge
        fade = 0.78 + 0.22 * math.sin(vy * math.pi)
        for x in range(S):
            # Subtle classic NYC deep maroon canvas with thin dark-gold/cream pinstripes every 64px
            lx = x % 64
            thin_stripe = lx in (30, 31, 32)
            weave = ((x ^ y) & 1) * 5
            grime = (0.86 + 0.18 * _hash2(x // 4, y // 4, 808)) * fade
            if thin_stripe:
                r, g, b = 178 * grime, 164 * grime, 138 * grime
            else:
                r, g, b = 104 * grime, 24 * grime, 26 * grime
            i3 = (y * S + x) * 3
            rgb[i3] = _clamp8(r + weave)
            rgb[i3 + 1] = _clamp8(g + weave)
            rgb[i3 + 2] = _clamp8(b + weave)
    return encode_png_rgb(S, S, rgb)


def _build_nyc_window_glass_png() -> bytes:
    """Dark interior-depth NYC window glass with subtle half-drawn blinds & soft edge grime."""
    S = 256
    rgb = bytearray(S * S * 3)
    for y in range(S):
        vy = y / float(S)
        blinds = (0.45 + 0.55 * math.sin(y * 1.15)) if (0.04 < vy < 0.36) else 0.0
        for x in range(S):
            vx = x / float(S)
            edge = max(abs(vx - 0.5) * 2.0, abs(vy - 0.5) * 2.0)
            dust = max(0.0, (edge - 0.74) / 0.26)
            # Subtle dark room interior gradient (darker at bottom, soft depth mid)
            room = (1.0 - abs(vx - 0.5) * 1.3) * max(0.0, 0.72 - vy)
            r = 14 + blinds * 24 + room * 16 + dust * 24
            g = 20 + blinds * 24 + room * 15 + dust * 24
            b = 26 + blinds * 22 + room * 14 + dust * 22
            i3 = (y * S + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = _clamp8(r), _clamp8(g), _clamp8(b)
    return encode_png_rgb(S, S, rgb)


def build_material_catalog(ph_tex: Dict[str, Dict[str, bytes]], cache_dir: Path) -> Dict[str, dict]:
    """Combine real Poly Haven CC0 photogrammetry maps with authentic NYC architectural material tuning."""
    bodega_sign_png = _build_bodega_sign_png(cache_dir)
    awning_png = _build_weathered_awning_png()
    glass_png = _build_nyc_window_glass_png()

    def ph_mat(
        tex_id: str,
        tint: List[float],
        rough_mul: float = 1.0,
        metal_mul: float = 1.0,
        normal_scale: float = 1.1,
        ao_strength: float = 0.85,
    ) -> dict:
        t = ph_tex[tex_id]
        return {
            "albedo": t["albedo"],
            "normal": t["normal"],
            "orm": t["orm"],
            "mime": t["mime"],
            "baseColorFactor": tint,
            "roughnessFactor": rough_mul,
            "metallicFactor": metal_mul,
            "normal_scale": normal_scale,
            "ao_strength": ao_strength,
        }

    return {
        # Real photographed weathered NYC red-brown brick (slightly desaturated for gritty GTA V look)
        "brick_nycha": ph_mat("red_brick", [0.84, 0.78, 0.76, 1.0], rough_mul=0.98, metal_mul=0.0, normal_scale=1.15),
        # Smooth monolithic dressed Sugar Hill brownstone sandstone (NO castle brick grid!)
        "brownstone": ph_mat("plastered_wall", [0.58, 0.40, 0.34, 1.0], rough_mul=0.95, metal_mul=0.0, normal_scale=0.65),
        "brownstone_dark": ph_mat("plastered_wall", [0.43, 0.29, 0.25, 1.0], rough_mul=0.98, metal_mul=0.0, normal_scale=0.75),
        # Smooth weathered Indiana limestone fascia
        "limestone": ph_mat("plastered_wall", [0.82, 0.79, 0.72, 1.0], rough_mul=0.92, metal_mul=0.0, normal_scale=0.55),
        # Real poured weathered concrete (canopies, monolithic window sills & lintels, curbs)
        "concrete": ph_mat("concrete_slab_wall", [0.88, 0.87, 0.84, 1.0], rough_mul=0.96, metal_mul=0.0, normal_scale=0.85),
        "concrete_dark": ph_mat("concrete_slab_wall", [0.52, 0.52, 0.51, 1.0], rough_mul=0.98, metal_mul=0.0, normal_scale=0.95),
        # Real corroded metals (wrought iron, DOT charcoal-bronze lamppost, weathered copper cornice)
        "wrought_iron": ph_mat("rusty_metal_04", [0.22, 0.22, 0.23, 1.0], rough_mul=0.68, metal_mul=0.85, normal_scale=0.70),
        "dot_bronze_steel": ph_mat("rusty_metal_04", [0.42, 0.39, 0.36, 1.0], rough_mul=0.62, metal_mul=0.82, normal_scale=0.65),
        "cornice_copper_dark": ph_mat("rusty_metal_04", [0.28, 0.36, 0.35, 1.0], rough_mul=0.72, metal_mul=0.70, normal_scale=0.75),
        # Painted / brushed structural metals
        "galvanized_steel": ph_mat("blue_metal_plate", [0.76, 0.78, 0.80, 1.0], rough_mul=0.58, metal_mul=0.88, normal_scale=0.55),
        "aluminum": ph_mat("blue_metal_plate", [0.92, 0.94, 0.96, 1.0], rough_mul=0.38, metal_mul=0.92, normal_scale=0.35),
        "window_frame": ph_mat("blue_metal_plate", [0.22, 0.23, 0.24, 1.0], rough_mul=0.62, metal_mul=0.45, normal_scale=0.40),
        "hoop_orange": ph_mat("blue_metal_plate", [0.92, 0.30, 0.08, 1.0], rough_mul=0.48, metal_mul=0.45, normal_scale=0.45),
        "backboard_white": ph_mat("blue_metal_plate", [0.92, 0.92, 0.89, 1.0], rough_mul=0.55, metal_mul=0.20, normal_scale=0.40),
        "ac_beige": ph_mat("blue_metal_plate", [0.80, 0.78, 0.72, 1.0], rough_mul=0.68, metal_mul=0.18, normal_scale=0.45),
        # Real galvanized corrugated roll-down security shutter
        "corrugated_steel": ph_mat("corrugated_iron", [0.78, 0.80, 0.82, 1.0], rough_mul=0.62, metal_mul=0.85, normal_scale=1.25),
        # Real weathered timber planks for rooftop water tower
        "cedar_wood": ph_mat("wood_plank_wall", [0.86, 0.80, 0.74, 1.0], rough_mul=0.95, metal_mul=0.0, normal_scale=1.10),
        # Architectural reflective NYC window glass (crisp sky reflections from real HDRI)
        "window_glass": {
            "albedo": glass_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.07,
            "metallicFactor": 0.18,
        },
        # Weathered deep-burgundy NYC deli canvas awning
        "awning_burgundy": {
            "albedo": awning_png,
            "normal": ph_tex["plastered_wall"]["normal"],
            "mime": "image/png",
            "normal_mime": "image/jpeg",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.90,
            "metallicFactor": 0.0,
            "normal_scale": 0.30,
        },
        # High-res weathered backlit NYC bodega signboard (subtle self-illumination for night/dusk)
        "bodega_sign": {
            "albedo": bodega_sign_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.28,
            "metallicFactor": 0.04,
            "emissive_albedo": True,
            "emissiveFactor": [0.28, 0.26, 0.22],
        },
        "led_emissive": {
            "baseColorFactor": [1.0, 0.97, 0.90, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.18,
            "emissiveFactor": [1.0, 0.95, 0.82],
        },
    }


# ---------------------------------------------------------------------------
# Pure-Python glTF 2.0 (.glb) Builder with Real PBR Maps + Vertex AO
# ---------------------------------------------------------------------------

def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_norm(a: Vec3) -> Vec3:
    length = math.sqrt(v_dot(a, a))
    return (0.0, 1.0, 0.0) if length < 1e-9 else (a[0] / length, a[1] / length, a[2] / length)


class MeshBuilder:
    def __init__(self, name: str, ground_ao_height: float = 0.65):
        self.name = name
        self.ground_ao_height = ground_ao_height
        self.buckets: Dict[str, dict] = {}

    def _bucket(self, mat: str) -> dict:
        if mat not in self.buckets:
            self.buckets[mat] = {"pos": [], "norm": [], "uv": [], "col": [], "idx": []}
        return self.buckets[mat]

    def _vertex_ao(self, p: Vec3, normal: Vec3, extra_ao: float) -> float:
        ao = extra_ao
        if self.ground_ao_height > 0.0 and p[1] < self.ground_ao_height:
            t = max(0.0, p[1] / self.ground_ao_height)
            ao *= 0.68 + 0.32 * (t * (2.0 - t))
        if normal[1] < -0.35:
            ao *= 0.78
        return max(0.32, min(1.0, ao))

    def add_tri(
        self,
        p0: Vec3,
        p1: Vec3,
        p2: Vec3,
        mat: str,
        n0: Vec3 | None = None,
        n1: Vec3 | None = None,
        n2: Vec3 | None = None,
        uvs: Tuple[UV2, UV2, UV2] | None = None,
        uv_scale: float = 0.48,
        ao: float = 1.0,
    ) -> None:
        b = self._bucket(mat)
        fn = v_norm(v_cross(v_sub(p1, p0), v_sub(p2, p0)))
        base = len(b["pos"]) // 3
        pts = (p0, p1, p2)
        norms = (n0 or fn, n1 or fn, n2 or fn)
        if uvs is None:
            ax, ay, az = abs(fn[0]), abs(fn[1]), abs(fn[2])
            if ay >= ax and ay >= az:
                uvs = tuple((p[0] * uv_scale, p[2] * uv_scale) for p in pts)  # type: ignore
            elif ax >= az:
                s = -1.0 if fn[0] > 0 else 1.0
                uvs = tuple((s * p[2] * uv_scale, -p[1] * uv_scale) for p in pts)  # type: ignore
            else:
                s = 1.0 if fn[2] >= 0 else -1.0
                uvs = tuple((s * p[0] * uv_scale, -p[1] * uv_scale) for p in pts)  # type: ignore
        for p, n, uv in zip(pts, norms, uvs):
            b["pos"].extend(p)
            b["norm"].extend(n)
            b["uv"].extend(uv)
            c = self._vertex_ao(p, n, ao)
            b["col"].extend((c, c, c))
        b["idx"].extend((base, base + 1, base + 2))

    def add_quad(
        self,
        p0: Vec3,
        p1: Vec3,
        p2: Vec3,
        p3: Vec3,
        mat: str,
        n0: Vec3 | None = None,
        n1: Vec3 | None = None,
        n2: Vec3 | None = None,
        n3: Vec3 | None = None,
        uvs: Tuple[UV2, UV2, UV2, UV2] | None = None,
        uv_scale: float = 0.48,
        ao: float = 1.0,
    ) -> None:
        uv_a = (uvs[0], uvs[1], uvs[2]) if uvs else None
        uv_b = (uvs[0], uvs[2], uvs[3]) if uvs else None
        self.add_tri(p0, p1, p2, mat, n0, n1, n2, uv_a, uv_scale, ao)
        self.add_tri(p0, p2, p3, mat, n0, n2, n3, uv_b, uv_scale, ao)

    def add_box(
        self,
        x0: float,
        y0: float,
        z0: float,
        x1: float,
        y1: float,
        z1: float,
        mat: str,
        uv_scale: float = 0.48,
        ao: float = 1.0,
    ) -> None:
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
        z0, z1 = min(z0, z1), max(z0, z1)
        if (x1 - x0) < 1e-6 or (y1 - y0) < 1e-6 or (z1 - z0) < 1e-6:
            return
        self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), mat, uv_scale=uv_scale, ao=ao)

    def add_sloped_prism(
        self,
        x0: float,
        x1: float,
        z_back: float,
        z_front: float,
        y_bot_back: float,
        y_bot_front: float,
        y_top_back: float,
        y_top_front: float,
        mat: str,
        uv_scale: float = 0.48,
        ao: float = 1.0,
    ) -> None:
        self.add_quad((x0, y_top_front, z_front), (x1, y_top_front, z_front), (x1, y_top_back, z_back), (x0, y_top_back, z_back), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y_bot_back, z_back), (x1, y_bot_back, z_back), (x1, y_bot_front, z_front), (x0, y_bot_front, z_front), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x1, y_bot_front, z_front), (x1, y_bot_back, z_back), (x1, y_top_back, z_back), (x1, y_top_front, z_front), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y_bot_back, z_back), (x0, y_bot_front, z_front), (x0, y_top_front, z_front), (x0, y_top_back, z_back), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x0, y_bot_front, z_front), (x1, y_bot_front, z_front), (x1, y_top_front, z_front), (x0, y_top_front, z_front), mat, uv_scale=uv_scale, ao=ao)
        self.add_quad((x1, y_bot_back, z_back), (x0, y_bot_back, z_back), (x0, y_top_back, z_back), (x1, y_top_back, z_back), mat, uv_scale=uv_scale, ao=ao)

    def add_prism(
        self,
        cx: float,
        cz: float,
        y0: float,
        y1: float,
        r0: float,
        r1: float,
        sides: int,
        mat: str,
        rot_offset: float = 0.0,
        smooth: bool = False,
        cap_top: bool = True,
        cap_bottom: bool = True,
        uv_scale: float = 0.48,
        ao: float = 1.0,
    ) -> None:
        step = 2.0 * math.pi / sides
        ring0: List[Vec3] = []
        ring1: List[Vec3] = []
        rnorms: List[Vec3] = []
        slope_y = (r0 - r1) / max(abs(y1 - y0), 1e-5)
        circum = 2.0 * math.pi * max(r0, r1, 0.1) * uv_scale
        for i in range(sides):
            a = rot_offset + i * step
            ca, sa = math.cos(a), -math.sin(a)
            ring0.append((cx + r0 * ca, y0, cz + r0 * sa))
            ring1.append((cx + r1 * ca, y1, cz + r1 * sa))
            rnorms.append(v_norm((ca, slope_y, sa)))
        for i in range(sides):
            j = (i + 1) % sides
            u0 = (i / float(sides)) * circum
            u1 = ((i + 1) / float(sides)) * circum
            v0, v1 = -y0 * uv_scale, -y1 * uv_scale
            uvs = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            if smooth:
                self.add_quad(ring0[i], ring0[j], ring1[j], ring1[i], mat, rnorms[i], rnorms[j], rnorms[j], rnorms[i], uvs=uvs, ao=ao)
            else:
                self.add_quad(ring0[i], ring0[j], ring1[j], ring1[i], mat, uvs=uvs, ao=ao)
        if cap_top and r1 > 1e-5:
            top_c = (cx, y1, cz)
            for i in range(sides):
                j = (i + 1) % sides
                self.add_tri(top_c, ring1[i], ring1[j], mat, (0, 1, 0), (0, 1, 0), (0, 1, 0), uv_scale=uv_scale, ao=ao)
        if cap_bottom and r0 > 1e-5:
            bot_c = (cx, y0, cz)
            for i in range(sides):
                j = (i + 1) % sides
                self.add_tri(bot_c, ring0[j], ring0[i], mat, (0, -1, 0), (0, -1, 0), (0, -1, 0), uv_scale=uv_scale, ao=ao)

    def add_tube(
        self,
        points: List[Vec3],
        r_start: float,
        r_end: float,
        sides: int,
        mat: str,
        closed: bool = False,
        smooth: bool = True,
        ao: float = 1.0,
    ) -> None:
        n_pts = len(points)
        if n_pts < 2:
            return
        rings: List[List[Vec3]] = []
        norms: List[List[Vec3]] = []
        for idx, p in enumerate(points):
            t_param = idx / max(n_pts - 1, 1)
            r = r_start + (r_end - r_start) * t_param
            if closed:
                tangent = v_norm(v_sub(points[(idx + 1) % n_pts], points[(idx - 1) % n_pts]))
            elif idx == 0:
                tangent = v_norm(v_sub(points[1], points[0]))
            elif idx == n_pts - 1:
                tangent = v_norm(v_sub(points[-1], points[-2]))
            else:
                tangent = v_norm(v_sub(points[idx + 1], points[idx - 1]))
            ref = (0.0, 0.0, 1.0) if abs(tangent[2]) < 0.92 else (1.0, 0.0, 0.0)
            normal = v_norm(v_cross(ref, tangent))
            binormal = v_norm(v_cross(tangent, normal))
            ring: List[Vec3] = []
            nring: List[Vec3] = []
            for s in range(sides):
                a = 2.0 * math.pi * s / sides
                radial = v_add(v_scale(normal, math.cos(a)), v_scale(binormal, math.sin(a)))
                ring.append(v_add(p, v_scale(radial, r)))
                nring.append(v_norm(radial))
            rings.append(ring)
            norms.append(nring)

        seg_count = n_pts if closed else n_pts - 1
        for i in range(seg_count):
            ni = (i + 1) % n_pts
            for s in range(sides):
                ns = (s + 1) % sides
                p0, p1 = rings[i][s], rings[i][ns]
                p2, p3 = rings[ni][ns], rings[ni][s]
                fn = v_cross(v_sub(p1, p0), v_sub(p2, p0))
                if v_dot(fn, norms[i][s]) < 0:
                    p0, p1, p2, p3 = p0, p3, p2, p1
                    if smooth:
                        self.add_quad(p0, p1, p2, p3, mat, norms[i][s], norms[ni][s], norms[ni][ns], norms[i][ns], ao=ao)
                    else:
                        self.add_quad(p0, p1, p2, p3, mat, ao=ao)
                else:
                    if smooth:
                        self.add_quad(p0, p1, p2, p3, mat, norms[i][s], norms[i][ns], norms[ni][ns], norms[ni][s], ao=ao)
                    else:
                        self.add_quad(p0, p1, p2, p3, mat, ao=ao)

    def add_strut(self, p0: Vec3, p1: Vec3, radius: float, sides: int, mat: str, ao: float = 1.0) -> None:
        self.add_tube([p0, p1], radius, radius, sides, mat, closed=False, smooth=(sides >= 8), ao=ao)

    def tri_count(self) -> int:
        return sum(len(b["idx"]) // 3 for b in self.buckets.values())

    def bounds(self) -> Tuple[Vec3, Vec3]:
        xs, ys, zs = [], [], []
        for b in self.buckets.values():
            pos = b["pos"]
            xs.extend(pos[0::3])
            ys.extend(pos[1::3])
            zs.extend(pos[2::3])
        return ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)) if not xs else ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    def export_glb(self, out_path: Path, mat_catalog: Dict[str, dict]) -> None:
        bin_chunks = bytearray()
        buffer_views = []
        accessors = []
        images = []
        textures = []
        primitives = []
        materials_out = []
        mat_to_idx: Dict[str, int] = {}
        img_cache: Dict[int, int] = {}

        def append_buffer(raw: bytes, target: int | None = None) -> int:
            while len(bin_chunks) % 4 != 0:
                bin_chunks.append(0)
            offset = len(bin_chunks)
            bin_chunks.extend(raw)
            bv: dict = {"buffer": 0, "byteOffset": offset, "byteLength": len(raw)}
            if target is not None:
                bv["target"] = target
            bv_idx = len(buffer_views)
            buffer_views.append(bv)
            return bv_idx

        def add_tex(raw_bytes: bytes, mime: str) -> int:
            key = id(raw_bytes)
            if key in img_cache:
                return img_cache[key]
            bv = append_buffer(raw_bytes, target=None)
            img_idx = len(images)
            images.append({"bufferView": bv, "mimeType": mime})
            tex_idx = len(textures)
            textures.append({"sampler": 0, "source": img_idx})
            img_cache[key] = tex_idx
            return tex_idx

        for mat_name, data in self.buckets.items():
            if not data["idx"]:
                continue
            if mat_name not in mat_to_idx:
                spec = mat_catalog[mat_name]
                pbr: dict = {
                    "baseColorFactor": spec.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0]),
                    "metallicFactor": spec.get("metallicFactor", 1.0),
                    "roughnessFactor": spec.get("roughnessFactor", 1.0),
                }
                mat_def: dict = {"name": mat_name, "pbrMetallicRoughness": pbr}
                t_alb = None
                if "albedo" in spec:
                    t_alb = add_tex(spec["albedo"], spec.get("mime", "image/jpeg"))
                    pbr["baseColorTexture"] = {"index": t_alb}
                if "orm" in spec:
                    t_orm = add_tex(spec["orm"], spec.get("mime", "image/jpeg"))
                    pbr["metallicRoughnessTexture"] = {"index": t_orm}
                    mat_def["occlusionTexture"] = {"index": t_orm, "strength": spec.get("ao_strength", 0.85)}
                if "normal" in spec:
                    t_nrm = add_tex(spec["normal"], spec.get("normal_mime", spec.get("mime", "image/jpeg")))
                    mat_def["normalTexture"] = {"index": t_nrm, "scale": spec.get("normal_scale", 1.0)}
                if "emissiveFactor" in spec:
                    mat_def["emissiveFactor"] = spec["emissiveFactor"]
                    if spec.get("emissive_albedo") and t_alb is not None:
                        mat_def["emissiveTexture"] = {"index": t_alb}
                mat_to_idx[mat_name] = len(materials_out)
                materials_out.append(mat_def)

            pos, norm, uv, col, idx = data["pos"], data["norm"], data["uv"], data["col"], data["idx"]
            vcount = len(pos) // 3

            bv_pos = append_buffer(struct.pack(f"<{len(pos)}f", *pos), 34962)
            bv_norm = append_buffer(struct.pack(f"<{len(norm)}f", *norm), 34962)
            bv_uv = append_buffer(struct.pack(f"<{len(uv)}f", *uv), 34962)
            bv_col = append_buffer(struct.pack(f"<{len(col)}f", *col), 34962)
            bv_idx = append_buffer(struct.pack(f"<{len(idx)}I", *idx), 34963)

            min_p = [min(pos[0::3]), min(pos[1::3]), min(pos[2::3])]
            max_p = [max(pos[0::3]), max(pos[1::3]), max(pos[2::3])]

            acc_pos = len(accessors)
            accessors.append({"bufferView": bv_pos, "componentType": 5126, "count": vcount, "type": "VEC3", "min": min_p, "max": max_p})
            acc_norm = len(accessors)
            accessors.append({"bufferView": bv_norm, "componentType": 5126, "count": vcount, "type": "VEC3"})
            acc_uv = len(accessors)
            accessors.append({"bufferView": bv_uv, "componentType": 5126, "count": vcount, "type": "VEC2"})
            acc_col = len(accessors)
            accessors.append({"bufferView": bv_col, "componentType": 5126, "count": vcount, "type": "VEC3"})
            acc_idx = len(accessors)
            accessors.append({"bufferView": bv_idx, "componentType": 5125, "count": len(idx), "type": "SCALAR"})

            primitives.append({
                "attributes": {
                    "POSITION": acc_pos,
                    "NORMAL": acc_norm,
                    "TEXCOORD_0": acc_uv,
                    "COLOR_0": acc_col,
                },
                "indices": acc_idx,
                "material": mat_to_idx[mat_name],
            })

        while len(bin_chunks) % 4 != 0:
            bin_chunks.append(0)

        gltf: dict = {
            "asset": {"version": "2.0", "generator": "NYC-Map Photogrammetry PBR Kit v3"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": self.name, "mesh": 0}],
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
            "materials": materials_out,
            "meshes": [{"name": self.name, "primitives": primitives}],
            "accessors": accessors,
            "bufferViews": buffer_views,
            "buffers": [{"byteLength": len(bin_chunks)}],
        }
        if images:
            gltf["images"] = images
            gltf["textures"] = textures

        json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        while len(json_bytes) % 4 != 0:
            json_bytes += b" "

        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunks)
        header = struct.pack("<4sII", b"glTF", 2, total_len)
        chunk0 = struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
        chunk1 = struct.pack("<I4s", len(bin_chunks), b"BIN\x00") + bytes(bin_chunks)
        out_path.write_bytes(header + chunk0 + chunk1)


# ---------------------------------------------------------------------------
# The 12 Photogrammetry-Textured NYC Architectural Kit-of-Parts Modules
# ---------------------------------------------------------------------------

def build_brownstone_stoop() -> MeshBuilder:
    m = MeshBuilder("brownstone_stoop")
    # Smooth monolithic cut Harlem/Sugar Hill brownstone stoop (front faces +Z)
    steps, step_h, step_d = 7, 0.205, 0.295
    stair_w, wall_t = 1.66, 0.26
    total_h = steps * step_h
    landing_d = 0.98
    z_front = landing_d + steps * step_d

    m.add_box(-stair_w / 2, 0.0, 0.0, stair_w / 2, total_h, landing_d, "brownstone")
    m.add_box(-stair_w / 2, total_h - 0.048, landing_d - 0.01, stair_w / 2, total_h + 0.008, landing_d + 0.028, "brownstone_dark")

    for i in range(steps):
        y_top = (steps - i) * step_h
        za = landing_d + i * step_d
        zb = za + step_d
        m.add_box(-stair_w / 2, 0.0, za, stair_w / 2, y_top, zb, "brownstone")
        m.add_box(-stair_w / 2, y_top - 0.044, zb - 0.015, stair_w / 2, y_top + 0.006, zb + 0.026, "brownstone_dark")

    bal_top_y, bal_bot_y = total_h + 0.84, 0.96
    for side in (-1, 1):
        wx0 = side * (stair_w / 2) if side > 0 else -(stair_w / 2 + wall_t)
        wx1 = wx0 + wall_t
        cx = (wx0 + wx1) * 0.5

        m.add_box(wx0, 0.0, 0.0, wx1, bal_top_y, landing_d, "brownstone")
        m.add_box(wx0 - 0.035, bal_top_y, -0.01, wx1 + 0.035, bal_top_y + 0.08, landing_d + 0.02, "brownstone_dark")
        m.add_sloped_prism(wx0, wx1, landing_d, z_front, 0.0, 0.0, bal_top_y, bal_bot_y, "brownstone")
        m.add_sloped_prism(
            wx0 - 0.035, wx1 + 0.035, landing_d, z_front,
            bal_top_y, bal_bot_y, bal_top_y + 0.08, bal_bot_y + 0.08, "brownstone_dark"
        )

        nz0, nz1 = z_front, z_front + 0.46
        m.add_box(wx0 - 0.055, 0.0, nz0, wx1 + 0.055, 0.22, nz1, "brownstone_dark")
        m.add_box(wx0 - 0.04, 0.22, nz0 + 0.015, wx1 + 0.04, 1.06, nz1 - 0.015, "brownstone")
        m.add_box(wx0 - 0.085, 1.06, nz0 - 0.03, wx1 + 0.085, 1.15, nz1 + 0.03, "brownstone_dark")
        m.add_box(wx0 - 0.045, 1.15, nz0 + 0.02, wx1 + 0.045, 1.22, nz1 - 0.02, "brownstone_dark")

        rail_h = 0.24
        p_back = (cx, bal_top_y + 0.08 + rail_h, 0.08)
        p_bend = (cx, bal_top_y + 0.08 + rail_h, landing_d)
        p_end = (cx, bal_bot_y + 0.08 + rail_h, z_front + 0.14)
        m.add_strut(p_back, p_bend, 0.022, 8, "wrought_iron")
        m.add_strut(p_bend, p_end, 0.022, 8, "wrought_iron")
        m.add_strut((cx, bal_top_y + 0.08, 0.12), (cx, bal_top_y + 0.08 + rail_h, 0.12), 0.014, 6, "wrought_iron")
        for k in range(4):
            t = k / 3.0
            sz = landing_d + t * (z_front + 0.04 - landing_d)
            sy = bal_top_y + 0.08 + t * (bal_bot_y - bal_top_y)
            m.add_strut((cx, sy, sz), (cx, sy + rail_h, sz), 0.014, 6, "wrought_iron")

    # Recessed semicircular arched garden-level doorway + iron security gate + low stone front wall
    gx1 = -(stair_w / 2 + wall_t)
    gx0 = gx1 - 1.12
    arch_cx, arch_r, spring_y = (gx0 + gx1) * 0.5, 0.42, 0.90
    m.add_box(gx0, 0.0, 0.0, gx0 + 0.14, total_h, landing_d, "brownstone")
    m.add_box(gx0 + 0.14, 0.0, 0.0, gx1, total_h, 0.22, "brownstone_dark", ao=0.60)
    m.add_quad((gx0 + 0.16, 0.02, 0.24), (gx1 - 0.02, 0.02, 0.24), (gx1 - 0.02, spring_y + arch_r, 0.24), (gx0 + 0.16, spring_y + arch_r, 0.24), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.55)
    for b_i in range(5):
        bx = gx0 + 0.22 + b_i * ((gx1 - gx0 - 0.30) / 4.0)
        m.add_box(bx - 0.01, 0.04, 0.26, bx + 0.01, spring_y + arch_r - 0.04, 0.29, "wrought_iron", ao=0.72)
    arch_segs = 12
    for i in range(arch_segs):
        a0 = math.pi * (i / arch_segs)
        a1 = math.pi * ((i + 1) / arch_segs)
        px0, py0 = arch_cx - arch_r * math.cos(a0), spring_y + arch_r * math.sin(a0)
        px1, py1 = arch_cx - arch_r * math.cos(a1), spring_y + arch_r * math.sin(a1)
        m.add_quad((px0, py0, landing_d), (px1, py1, landing_d), (px1, total_h, landing_d), (px0, total_h, landing_d), "brownstone")
        m.add_quad((px0, py0, 0.22), (px1, py1, 0.22), (px1, py1, landing_d), (px0, py0, landing_d), "brownstone_dark", ao=0.66)
    m.add_box(gx0 - 0.02, total_h - 0.06, 0.0, gx1, total_h + 0.02, landing_d + 0.03, "brownstone_dark")

    m.add_box(gx0, 0.0, z_front, gx1, 0.44, z_front + 0.24, "brownstone")
    m.add_box(gx0 - 0.02, 0.44, z_front - 0.02, gx1 + 0.02, 0.50, z_front + 0.26, "brownstone_dark")
    m.add_box(gx0 + 0.04, 1.06, z_front + 0.10, gx1 - 0.04, 1.10, z_front + 0.14, "wrought_iron")
    for p in range(7):
        px = gx0 + 0.10 + p * ((gx1 - gx0 - 0.20) / 6.0)
        m.add_box(px - 0.011, 0.50, z_front + 0.105, px + 0.011, 1.16, z_front + 0.135, "wrought_iron")
    return m


def build_curved_bay_window() -> MeshBuilder:
    m = MeshBuilder("curved_bay_window", ground_ao_height=0.30)
    # Smooth monolithic dressed Sugar Hill bow-front bay with 3 FLAT recessed double-hung windows
    R = 1.50
    H = 3.30
    recess = 0.22
    slices = 24
    a_min, a_max = -math.pi * 0.5, math.pi * 0.5
    win_spans = [(3, 6), (9, 15), (18, 21)]
    win_slices = {i for s0, s1 in win_spans for i in range(s0, s1)}

    def arc_pt(radius: float, angle: float, y: float) -> Vec3:
        return (radius * math.sin(angle), y, radius * math.cos(angle))

    def arc_uv(radius: float, a0: float, a1: float, y0: float, y1: float, scale: float = 0.45) -> Tuple[UV2, UV2, UV2, UV2]:
        return (((a0 * radius) * scale, -y0 * scale), ((a1 * radius) * scale, -y0 * scale), ((a1 * radius) * scale, -y1 * scale), ((a0 * radius) * scale, -y1 * scale))

    center_top, center_bot = (0.0, H, 0.0), (0.0, 0.0, 0.0)

    for i in range(slices):
        a0 = a_min + (a_max - a_min) * (i / slices)
        a1 = a_min + (a_max - a_min) * ((i + 1) / slices)
        n0 = (math.sin(a0), 0.0, math.cos(a0))
        n1 = (math.sin(a1), 0.0, math.cos(a1))

        m.add_tri(center_top, arc_pt(R, a0, H), arc_pt(R, a1, H), "brownstone_dark", (0, 1, 0), (0, 1, 0), (0, 1, 0))
        m.add_tri(center_bot, arc_pt(R, a1, 0.0), arc_pt(R, a0, 0.0), "brownstone_dark", (0, -1, 0), (0, -1, 0), (0, -1, 0))

        if i not in win_slices:
            m.add_quad(arc_pt(R, a0, 0.0), arc_pt(R, a1, 0.0), arc_pt(R, a1, H), arc_pt(R, a0, H), "brownstone", n0, n1, n1, n0, uvs=arc_uv(R, a0, a1, 0.0, H))
        else:
            m.add_quad(arc_pt(R, a0, 0.0), arc_pt(R, a1, 0.0), arc_pt(R, a1, 0.78), arc_pt(R, a0, 0.78), "brownstone", n0, n1, n1, n0, uvs=arc_uv(R, a0, a1, 0.0, 0.78))
            m.add_quad(arc_pt(R, a0, 2.71), arc_pt(R, a1, 2.71), arc_pt(R, a1, H), arc_pt(R, a0, H), "brownstone", n0, n1, n1, n0, uvs=arc_uv(R, a0, a1, 2.71, H))
            Rs = R + 0.075
            m.add_quad(arc_pt(Rs, a0, 0.77), arc_pt(Rs, a1, 0.77), arc_pt(Rs, a1, 0.86), arc_pt(Rs, a0, 0.86), "brownstone_dark", n0, n1, n1, n0, uvs=arc_uv(Rs, a0, a1, 0.77, 0.86))
            m.add_quad(arc_pt(R, a0, 0.77), arc_pt(R, a1, 0.77), arc_pt(Rs, a1, 0.77), arc_pt(Rs, a0, 0.77), "brownstone_dark", ao=0.72)
            m.add_quad(arc_pt(Rs, a0, 2.55), arc_pt(Rs, a1, 2.55), arc_pt(Rs, a1, 2.71), arc_pt(Rs, a0, 2.71), "brownstone_dark", n0, n1, n1, n0, uvs=arc_uv(Rs, a0, a1, 2.55, 2.71))
            m.add_quad(arc_pt(Rs, a0, 2.71), arc_pt(Rs, a1, 2.71), arc_pt(R, a1, 2.71), arc_pt(R, a0, 2.71), "brownstone_dark")

        for y0, y1, dr, mat in (
            (0.0, 0.14, 0.055, "brownstone_dark"),
            (0.66, 0.75, 0.045, "brownstone_dark"),
            (2.88, 3.00, 0.065, "brownstone_dark"),
            (3.00, 3.15, 0.145, "brownstone"),
            (3.15, 3.30, 0.235, "brownstone_dark"),
        ):
            ro = R + dr
            m.add_quad(arc_pt(ro, a0, y0), arc_pt(ro, a1, y0), arc_pt(ro, a1, y1), arc_pt(ro, a0, y1), mat, n0, n1, n1, n0, uvs=arc_uv(ro, a0, a1, y0, y1))
            m.add_quad(arc_pt(ro, a0, y1), arc_pt(ro, a1, y1), arc_pt(R, a1, y1), arc_pt(R, a0, y1), mat)
            m.add_quad(arc_pt(R, a0, y0), arc_pt(R, a1, y0), arc_pt(ro, a1, y0), arc_pt(ro, a0, y0), mat, ao=0.70)

        if i % 2 == 0:
            am = (a0 + a1) * 0.5
            da = (a1 - a0) * 0.32
            rd = R + 0.165
            m.add_quad(arc_pt(rd, am - da, 3.00), arc_pt(rd, am + da, 3.00), arc_pt(rd, am + da, 3.13), arc_pt(rd, am - da, 3.13), "brownstone_dark", ao=0.78)
            m.add_quad(arc_pt(R, am - da, 3.00), arc_pt(R, am + da, 3.00), arc_pt(rd, am + da, 3.00), arc_pt(rd, am - da, 3.00), "brownstone_dark", ao=0.64)

    # 3 FLAT recessed chord windows (true architectural panes — zero warped reflections)
    Rg = R - recess
    Rs = R + 0.075
    for s0, s1 in win_spans:
        a0 = a_min + (a_max - a_min) * (s0 / slices)
        a1 = a_min + (a_max - a_min) * (s1 / slices)
        am = (a0 + a1) * 0.5
        out_n = (math.sin(am), 0.0, math.cos(am))
        gl_bl = arc_pt(Rg, a0, 0.86)
        gl_br = arc_pt(Rg, a1, 0.86)
        gl_tr = arc_pt(Rg, a1, 2.55)
        gl_tl = arc_pt(Rg, a0, 2.55)
        m.add_quad(gl_bl, gl_br, gl_tr, gl_tl, "window_glass", out_n, out_n, out_n, out_n, uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.84)

        def push_out(p: Vec3, d: float) -> Vec3:
            return v_add(p, v_scale(out_n, d))

        for y0, y1 in ((0.86, 0.93), (1.67, 1.74), (2.48, 2.55)):
            fa = push_out((gl_bl[0], y0, gl_bl[2]), 0.035)
            fb = push_out((gl_br[0], y0, gl_br[2]), 0.035)
            fc = push_out((gl_br[0], y1, gl_br[2]), 0.035)
            fd = push_out((gl_bl[0], y1, gl_bl[2]), 0.035)
            m.add_quad(fa, fb, fc, fd, "window_frame", out_n, out_n, out_n, out_n, ao=0.76)

        # Stone sill top & lintel soffit bridging curved outer edge to flat recessed window
        m.add_quad(arc_pt(Rs, a0, 0.86), arc_pt(Rs, a1, 0.86), gl_br, gl_bl, "brownstone_dark", ao=0.88)
        m.add_quad(gl_tl, gl_tr, arc_pt(Rs, a1, 2.55), arc_pt(Rs, a0, 2.55), "brownstone_dark", ao=0.62)
        # Left & right recessed stone jamb reveals
        m.add_quad(arc_pt(R, a0, 0.86), gl_bl, gl_tl, arc_pt(R, a0, 2.55), "brownstone_dark", ao=0.66)
        m.add_quad(gl_br, arc_pt(R, a1, 0.86), arc_pt(R, a1, 2.55), gl_tr, "brownstone_dark", ao=0.66)

    # Flush watertight backing wall slab at z = -0.22..0.0 with closed molding returns
    m.add_box(-R - 0.06, 0.0, -0.22, R + 0.06, H, 0.0, "brownstone_dark")
    for y0, y1, dr, mat in (
        (0.0, 0.14, 0.055, "brownstone_dark"),
        (0.66, 0.75, 0.045, "brownstone_dark"),
        (2.88, 3.00, 0.065, "brownstone_dark"),
        (3.00, 3.15, 0.145, "brownstone"),
        (3.15, 3.30, 0.235, "brownstone_dark"),
    ):
        m.add_box(-R - dr, y0, -0.22, -R, y1, 0.0, mat)
        m.add_box(R, y0, -0.22, R + dr, y1, 0.0, mat)
    return m


def build_nycha_recessed_window() -> MeshBuilder:
    m = MeshBuilder("nycha_recessed_window", ground_ao_height=0.25)
    # Zero Z-fighting: brick stops cleanly at y=0.23 below the solid cast-concrete sill (0.23..0.32)
    w, d = 1.24, 0.22
    m.add_box(-0.92, 0.0, 0.0, 0.92, 0.23, d, "brick_nycha", uv_scale=0.58)
    m.add_box(-0.92, 2.20, 0.0, 0.92, 2.44, d, "brick_nycha", uv_scale=0.58)
    # Side brick piers (0.23..2.20, stopping cleanly outside sill/lintel horizontal bounds)
    m.add_box(-0.92, 0.23, 0.0, -w / 2 - 0.09, 2.20, d, "brick_nycha", uv_scale=0.58)
    m.add_box(w / 2 + 0.09, 0.23, 0.0, 0.92, 2.20, d, "brick_nycha", uv_scale=0.58)
    # Inner brick jambs between sill (0.32) and lintel (2.04)
    m.add_box(-w / 2 - 0.09, 0.32, 0.0, -w / 2, 2.04, d, "brick_nycha", uv_scale=0.58)
    m.add_box(w / 2, 0.32, 0.0, w / 2 + 0.09, 2.04, d, "brick_nycha", uv_scale=0.58)

    # Monolithic poured-concrete sill & lintel beams (zero overlap with brick)
    m.add_box(-w / 2 - 0.09, 0.23, 0.0, w / 2 + 0.09, 0.32, d + 0.09, "concrete")
    m.add_box(-w / 2 - 0.09, 2.04, 0.0, w / 2 + 0.09, 2.20, d + 0.05, "concrete")

    # Recessed reflective glass plane + dark interior backing
    m.add_quad((-w / 2, 0.32, 0.05), (w / 2, 0.32, 0.05), (w / 2, 2.04, 0.05), (-w / 2, 2.04, 0.05), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.82)
    m.add_box(-w / 2, 0.32, 0.0, w / 2, 2.04, 0.04, "concrete_dark", ao=0.55)

    # Double-hung sash frame + meeting rail + vertical mullion
    ft = 0.055
    m.add_box(-w / 2, 0.32, 0.05, -w / 2 + ft, 2.04, 0.12, "window_frame", ao=0.72)
    m.add_box(w / 2 - ft, 0.32, 0.05, w / 2, 2.04, 0.12, "window_frame", ao=0.72)
    m.add_box(-w / 2, 0.32, 0.05, w / 2, 0.32 + ft, 0.12, "window_frame", ao=0.72)
    m.add_box(-w / 2, 2.04 - ft, 0.05, w / 2, 2.04, 0.12, "window_frame", ao=0.68)
    m.add_box(-w / 2, 1.15, 0.06, w / 2, 1.21, 0.13, "window_frame", ao=0.78)
    m.add_box(-0.018, 0.32, 0.06, 0.018, 2.04, 0.10, "window_frame", ao=0.78)
    return m


def build_window_ac_unit() -> MeshBuilder:
    m = MeshBuilder("window_ac_unit", ground_ao_height=0.0)
    m.add_box(-0.28, 0.0, -0.18, 0.28, 0.36, 0.35, "ac_beige", uv_scale=1.0)
    m.add_box(-0.46, 0.02, -0.04, -0.28, 0.34, 0.02, "window_frame")
    m.add_box(0.28, 0.02, -0.04, 0.46, 0.34, 0.02, "window_frame")
    m.add_box(-0.24, 0.04, 0.34, 0.24, 0.32, 0.365, "wrought_iron", ao=0.65)
    for i in range(6):
        y = 0.062 + i * 0.043
        m.add_box(-0.23, y, 0.355, 0.23, y + 0.018, 0.38, "ac_beige")
    for sx in (-0.20, 0.20):
        m.add_box(sx - 0.022, -0.03, 0.0, sx + 0.022, 0.0, 0.33, "galvanized_steel")
        m.add_strut((sx, -0.015, 0.29), (sx, -0.26, 0.02), 0.016, 6, "galvanized_steel")
    return m


def build_wrought_iron_fence() -> MeshBuilder:
    m = MeshBuilder("wrought_iron_fence")
    length, curb_h, fence_h = 2.40, 0.25, 1.48
    m.add_box(-length / 2, 0.0, -0.11, length / 2, curb_h, 0.11, "concrete")
    for sx in (-length / 2 + 0.045, length / 2 - 0.045):
        m.add_box(sx - 0.045, curb_h, -0.045, sx + 0.045, fence_h + 0.10, 0.045, "wrought_iron")
        m.add_box(sx - 0.06, fence_h + 0.10, -0.06, sx + 0.06, fence_h + 0.15, 0.06, "wrought_iron")
        m.add_prism(sx, 0.0, fence_h + 0.15, fence_h + 0.25, 0.044, 0.004, 4, "wrought_iron", rot_offset=math.pi / 4)
    for ry in (curb_h + 0.10, fence_h - 0.22, fence_h):
        m.add_box(-length / 2 + 0.04, ry - 0.02, -0.022, length / 2 - 0.04, ry + 0.02, 0.022, "wrought_iron")
    for i in range(1, 16):
        px = -length / 2 + (length * i / 16.0)
        m.add_box(px - 0.011, curb_h + 0.08, -0.011, px + 0.011, fence_h + 0.09, 0.011, "wrought_iron")
        m.add_prism(px, 0.0, fence_h + 0.09, fence_h + 0.17, 0.018, 0.002, 4, "wrought_iron", rot_offset=math.pi / 4)
    return m


def build_bodega_storefront() -> MeshBuilder:
    m = MeshBuilder("bodega_storefront")
    # 4.4m x 3.85m NYC corner deli bay (zero Z-fighting, weathered burgundy canvas, backlit TrueType sign)
    W, pier_top, fascia_top = 4.40, 2.75, 3.74

    m.add_box(-W / 2, 0.0, -0.38, -W / 2 + 0.36, pier_top, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(W / 2 - 0.36, 0.0, -0.38, W / 2, pier_top, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2, pier_top, -0.38, W / 2, fascia_top, 0.02, "limestone", uv_scale=0.45)
    m.add_box(-W / 2 - 0.03, fascia_top, -0.40, W / 2 + 0.03, fascia_top + 0.11, 0.09, "concrete")

    # Sidewalk entry threshold + metal sidewalk cellar hatch doors
    m.add_box(-W / 2 + 0.36, 0.0, -0.38, W / 2 - 0.36, 0.04, 0.04, "concrete")
    m.add_box(-W / 2 + 0.38, 0.0, 0.06, -0.32, 0.045, 1.05, "dot_bronze_steel")
    m.add_box(-1.12, 0.045, 0.08, -1.06, 0.058, 1.03, "wrought_iron")

    # Recessed storefront display window + dark concrete bulkhead
    m.add_box(-W / 2 + 0.36, 0.04, -0.34, 0.70, 0.60, -0.14, "concrete_dark", ao=0.80)
    m.add_quad((-W / 2 + 0.38, 0.60, -0.24), (0.68, 0.60, -0.24), (0.68, 2.46, -0.24), (-W / 2 + 0.38, 2.46, -0.24), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.75)
    m.add_box(-W / 2 + 0.36, 0.60, -0.36, 0.70, 2.46, -0.28, "concrete_dark", ao=0.50)

    for mx in (-W / 2 + 0.39, -0.60, 0.70, 1.81):
        m.add_box(mx - 0.032, 0.04, -0.28, mx + 0.032, 2.54, -0.18, "aluminum")
    m.add_box(-W / 2 + 0.36, 2.46, -0.28, W / 2 - 0.36, 2.54, -0.18, "aluminum")
    m.add_box(-W / 2 + 0.36, 2.54, -0.34, W / 2 - 0.36, pier_top, -0.20, "concrete_dark", ao=0.65)

    # Recessed glass bodega door + brushed aluminum kickplate & pull handle
    m.add_box(0.75, 0.04, -0.29, 1.76, 0.32, -0.23, "aluminum")
    m.add_quad((0.76, 0.32, -0.25), (1.75, 0.32, -0.25), (1.75, 2.28, -0.25), (0.76, 2.28, -0.25), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.72)
    m.add_box(0.75, 0.32, -0.34, 1.76, 2.28, -0.28, "concrete_dark", ao=0.50)
    m.add_box(0.75, 2.26, -0.29, 1.76, 2.34, -0.22, "aluminum")
    m.add_box(0.84, 0.94, -0.22, 0.89, 1.28, -0.14, "aluminum")

    # Corrugated galvanized roll-down security gate housing & shutter
    m.add_box(-W / 2 + 0.36, 2.48, -0.10, W / 2 - 0.36, 2.75, 0.16, "galvanized_steel")
    m.add_box(-W / 2 + 0.38, 1.96, -0.03, 0.68, 2.48, 0.03, "corrugated_steel", uv_scale=0.85)

    # Weathered deep-burgundy NYC deli canvas awning
    aw_w = W - 0.54
    p_tl, p_tr = (-aw_w / 2, 2.84, 0.025), (aw_w / 2, 2.84, 0.025)
    p_bl, p_br = (-aw_w / 2, 2.28, 1.12), (aw_w / 2, 2.28, 1.12)
    m.add_quad(p_bl, p_br, p_tr, p_tl, "awning_burgundy", uvs=((0, 1), (2.0, 1), (2.0, 0), (0, 0)))
    m.add_quad(p_tl, p_tr, p_br, p_bl, "concrete_dark", ao=0.65)
    m.add_tri((-aw_w / 2, 2.28, 0.025), (-aw_w / 2, 2.28, 1.12), (-aw_w / 2, 2.84, 0.025), "awning_burgundy")
    m.add_tri((aw_w / 2, 2.28, 1.12), (aw_w / 2, 2.28, 0.025), (aw_w / 2, 2.84, 0.025), "awning_burgundy")
    m.add_quad((-aw_w / 2, 2.06, 1.125), (aw_w / 2, 2.06, 1.125), (aw_w / 2, 2.28, 1.125), (-aw_w / 2, 2.28, 1.125), "awning_burgundy", uvs=((0, 1), (2.0, 1), (2.0, 0.8), (0, 0.8)))
    m.add_box(-aw_w / 2, 2.06, 1.09, aw_w / 2, 2.28, 1.12, "concrete_dark")

    # Backlit framed bodega signboard ("ST. NICHOLAS GOURMET DELI")
    m.add_box(-aw_w / 2, 2.94, 0.025, aw_w / 2, 3.66, 0.16, "window_frame")
    m.add_quad(
        (-aw_w / 2 + 0.05, 2.99, 0.165), (aw_w / 2 - 0.05, 2.99, 0.165),
        (aw_w / 2 - 0.05, 3.61, 0.165), (-aw_w / 2 + 0.05, 3.61, 0.165),
        "bodega_sign", uvs=((0, 1), (1, 1), (1, 0), (0, 0))
    )
    return m


def build_fire_escape_balcony() -> MeshBuilder:
    m = MeshBuilder("fire_escape_balcony", ground_ao_height=0.0)
    W, D = 3.00, 1.05
    m.add_box(-W / 2, 0.0, 0.0, W / 2, 0.08, 0.06, "wrought_iron")
    m.add_box(-W / 2, 0.0, D - 0.06, W / 2, 0.08, D, "wrought_iron")
    m.add_box(-W / 2, 0.0, 0.0, -W / 2 + 0.06, 0.08, D, "wrought_iron")
    m.add_box(W / 2 - 0.06, 0.0, 0.0, W / 2, 0.08, D, "wrought_iron")
    for i in range(1, 14):
        z = i * (D / 14.0)
        m.add_box(-W / 2 + 0.05, 0.03, z - 0.012, W / 2 - 0.05, 0.06, z + 0.012, "wrought_iron")
    for bx in (-W / 2 + 0.25, 0.0, W / 2 - 0.25):
        m.add_strut((bx, 0.02, D - 0.10), (bx, -0.78, 0.02), 0.025, 6, "wrought_iron")
    rh = 0.96
    m.add_box(-W / 2, rh - 0.03, D - 0.04, W / 2, rh, D, "wrought_iron")
    m.add_box(-W / 2, rh - 0.03, 0.0, -W / 2 + 0.04, rh, D, "wrought_iron")
    m.add_box(W / 2 - 0.04, rh - 0.03, 0.0, W / 2, rh, D, "wrought_iron")
    for i in range(21):
        px = -W / 2 + (W * i / 20.0)
        m.add_box(px - 0.01, 0.06, D - 0.03, px + 0.01, rh, D - 0.01, "wrought_iron")
    for side in (-W / 2 + 0.02, W / 2 - 0.02):
        for j in range(1, 7):
            pz = j * (D / 7.0)
            m.add_box(side - 0.01, 0.06, pz - 0.01, side + 0.01, rh, pz + 0.01, "wrought_iron")
    s_x0, s_x1, s_y0, s_y1 = -0.95, 1.15, 0.05, 2.75
    for sz in (0.28, 0.78):
        m.add_strut((s_x0, s_y0, sz), (s_x1, s_y1, sz), 0.026, 6, "wrought_iron")
        m.add_strut((s_x0, s_y0 + 0.85, sz), (s_x1, s_y1 + 0.85, sz), 0.016, 6, "wrought_iron")
    for step in range(9):
        t = (step + 0.5) / 9.0
        tx, ty = s_x0 + (s_x1 - s_x0) * t, s_y0 + (s_y1 - s_y0) * t
        m.add_box(tx - 0.09, ty - 0.015, 0.28, tx + 0.09, ty + 0.015, 0.78, "wrought_iron")
    return m


def build_nycha_entry_canopy() -> MeshBuilder:
    m = MeshBuilder("nycha_entry_canopy")
    W, H = 3.80, 3.25
    m.add_box(-W / 2, 0.0, -0.60, W / 2, 0.16, 1.18, "concrete")
    m.add_box(-W / 2, 0.16, -0.65, -W / 2 + 0.56, H, 0.25, "brick_nycha", uv_scale=0.58)
    m.add_box(W / 2 - 0.56, 0.16, -0.65, W / 2, H, 0.25, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2 - 0.18, 2.68, -0.65, W / 2 + 0.18, 3.04, 1.48, "concrete")
    m.add_box(-W / 2 - 0.22, 2.98, -0.65, W / 2 + 0.22, 3.09, 1.52, "concrete_dark")
    m.add_box(-0.36, 2.65, 0.52, 0.36, 2.69, 0.86, "led_emissive")
    m.add_box(-1.34, 0.16, -0.60, 1.34, 2.68, -0.50, "window_frame", ao=0.72)
    for dx0, dx1 in ((-1.18, -0.04), (0.04, 1.18)):
        m.add_box(dx0, 0.18, -0.50, dx1, 1.14, -0.43, "dot_bronze_steel", ao=0.78)
        m.add_quad((dx0 + 0.12, 1.14, -0.46), (dx1 - 0.12, 1.14, -0.46), (dx1 - 0.12, 2.30, -0.46), (dx0 + 0.12, 2.30, -0.46), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.75)
        m.add_box(dx0, 2.30, -0.50, dx1, 2.58, -0.43, "dot_bronze_steel", ao=0.78)
    m.add_box(-0.16, 0.96, -0.43, -0.11, 1.38, -0.35, "aluminum")
    m.add_box(0.11, 0.96, -0.43, 0.16, 1.38, -0.35, "aluminum")
    m.add_box(W / 2 - 0.42, 1.28, 0.24, W / 2 - 0.14, 1.66, 0.30, "aluminum")
    return m


def build_nyc_octagonal_streetlight() -> MeshBuilder:
    m = MeshBuilder("nyc_octagonal_streetlight")
    rot8 = math.pi / 8.0
    m.add_prism(0.0, 0.0, 0.0, 0.09, 0.32, 0.30, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 0.09, 1.42, 0.25, 0.165, 8, "dot_bronze_steel", rot_offset=rot8)
    apothem0, apothem1 = 0.25 * math.cos(rot8), 0.165 * math.cos(rot8)
    hy0, hy1 = 0.34, 0.84
    tz0 = apothem0 + (apothem1 - apothem0) * ((hy0 - 0.09) / (1.42 - 0.09))
    tz1 = apothem0 + (apothem1 - apothem0) * ((hy1 - 0.09) / (1.42 - 0.09))
    hw = 0.068
    m.add_quad((-hw, hy0, tz0 + 0.012), (hw, hy0, tz0 + 0.012), (hw, hy1, tz1 + 0.012), (-hw, hy1, tz1 + 0.012), "wrought_iron")
    m.add_quad((-hw, hy0, tz0), (-hw, hy0, tz0 + 0.012), (-hw, hy1, tz1 + 0.012), (-hw, hy1, tz1), "wrought_iron")
    m.add_quad((hw, hy0, tz0 + 0.012), (hw, hy0, tz0), (hw, hy1, tz1), (hw, hy1, tz1 + 0.012), "wrought_iron")
    m.add_quad((-hw, hy1, tz1 + 0.012), (hw, hy1, tz1 + 0.012), (hw, hy1, tz1), (-hw, hy1, tz1), "wrought_iron")
    m.add_quad((-hw, hy0, tz0), (hw, hy0, tz0), (hw, hy0, tz0 + 0.012), (-hw, hy0, tz0 + 0.012), "wrought_iron")

    m.add_prism(0.0, 0.0, 1.42, 1.54, 0.185, 0.155, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 1.54, 8.18, 0.145, 0.082, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 8.18, 8.28, 0.105, 0.095, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 8.28, 8.42, 0.075, 0.020, 8, "dot_bronze_steel", rot_offset=rot8)

    upper_arm = [(0.05 + 2.50 * (i / 14.0), 7.72 + 0.68 * math.sin((i / 14.0) * math.pi * 0.68), 0.0) for i in range(15)]
    m.add_tube(upper_arm, 0.048, 0.030, 8, "dot_bronze_steel")
    lower_arm = [(0.07 + 1.48 * ((i / 11.0) ** 0.85), 6.38 + 1.96 * math.sin((i / 11.0) * math.pi * 0.5), 0.0) for i in range(12)]
    m.add_tube(lower_arm, 0.032, 0.024, 8, "dot_bronze_steel")

    fx, fy = upper_arm[-1][0], upper_arm[-1][1]
    m.add_box(fx - 0.06, fy - 0.048, -0.10, fx + 0.08, fy + 0.048, 0.10, "dot_bronze_steel")
    m.add_box(fx + 0.06, fy - 0.055, -0.135, fx + 0.62, fy + 0.055, 0.135, "dot_bronze_steel")
    m.add_box(fx + 0.10, fy + 0.048, -0.095, fx + 0.54, fy + 0.082, 0.095, "wrought_iron")
    m.add_box(fx + 0.12, fy - 0.066, -0.095, fx + 0.54, fy - 0.052, 0.095, "led_emissive")
    return m


def build_nyc_basketball_hoop() -> MeshBuilder:
    m = MeshBuilder("nyc_basketball_hoop")
    m.add_prism(0.0, 0.0, 0.0, 0.12, 0.24, 0.22, 12, "concrete", smooth=True)
    pole_pts: List[Vec3] = [(0.0, 0.12, 0.0), (0.0, 2.95, 0.0)]
    for i in range(1, 10):
        a = (math.pi * 0.5) * (i / 9.0)
        pole_pts.append((0.0, 2.95 + 0.60 * math.sin(a), 0.60 * (1.0 - math.cos(a))))
    pole_pts.extend([(0.0, 3.55, 1.22), (0.0, 3.24, 1.28)])
    m.add_tube(pole_pts, 0.092, 0.080, 14, "galvanized_steel", smooth=True)

    bz = 1.32
    m.add_box(-0.685, 2.92, bz, 0.685, 3.72, bz + 0.045, "backboard_white")
    m.add_box(-0.46, 3.72, bz, 0.46, 3.84, bz + 0.045, "backboard_white")
    m.add_box(-0.685, 2.92, bz + 0.044, 0.685, 2.97, bz + 0.054, "hoop_orange")
    m.add_box(-0.685, 2.92, bz + 0.044, -0.635, 3.72, bz + 0.054, "hoop_orange")
    m.add_box(0.635, 2.92, bz + 0.044, 0.685, 3.72, bz + 0.054, "hoop_orange")
    m.add_box(-0.30, 3.05, bz + 0.044, 0.30, 3.09, bz + 0.054, "hoop_orange")
    m.add_box(-0.30, 3.46, bz + 0.044, 0.30, 3.50, bz + 0.054, "hoop_orange")
    m.add_box(-0.30, 3.05, bz + 0.044, -0.26, 3.50, bz + 0.054, "hoop_orange")
    m.add_box(0.26, 3.05, bz + 0.044, 0.30, 3.50, bz + 0.054, "hoop_orange")

    rim_y, rim_r = 3.048, 0.2286
    rim_cz = bz + 0.045 + 0.15 + rim_r
    m.add_box(-0.08, rim_y - 0.10, bz + 0.045, 0.08, rim_y + 0.04, bz + 0.20, "hoop_orange")
    for dy in (0.0, -0.024):
        ring_pts = [(rim_r * math.cos(2 * math.pi * k / 20), rim_y + dy, rim_cz + rim_r * math.sin(2 * math.pi * k / 20)) for k in range(20)]
        m.add_tube(ring_pts, 0.011, 0.011, 6, "hoop_orange", closed=True, smooth=True)

    for k in range(12):
        a0, a1, am = 2 * math.pi * k / 12, 2 * math.pi * ((k + 1) % 12) / 12, 2 * math.pi * (k + 0.5) / 12
        top0 = (rim_r * math.cos(a0), rim_y - 0.02, rim_cz + rim_r * math.sin(a0))
        top1 = (rim_r * math.cos(a1), rim_y - 0.02, rim_cz + rim_r * math.sin(a1))
        mid = (rim_r * 0.72 * math.cos(am), rim_y - 0.23, rim_cz + rim_r * 0.72 * math.sin(am))
        bot0 = (rim_r * 0.56 * math.cos(a0), rim_y - 0.43, rim_cz + rim_r * 0.56 * math.sin(a0))
        bot1 = (rim_r * 0.56 * math.cos(a1), rim_y - 0.43, rim_cz + rim_r * 0.56 * math.sin(a1))
        m.add_strut(top0, mid, 0.0055, 4, "galvanized_steel")
        m.add_strut(top1, mid, 0.0055, 4, "galvanized_steel")
        m.add_strut(mid, bot0, 0.0055, 4, "galvanized_steel")
        m.add_strut(mid, bot1, 0.0055, 4, "galvanized_steel")
    return m


def build_rooftop_water_tower() -> MeshBuilder:
    m = MeshBuilder("rooftop_water_tower")
    leg_h, leg_bot, leg_top = 2.85, 1.48, 1.18
    cb = [(-leg_bot, 0.0, -leg_bot), (leg_bot, 0.0, -leg_bot), (leg_bot, 0.0, leg_bot), (-leg_bot, 0.0, leg_bot)]
    ct = [(-leg_top, leg_h, -leg_top), (leg_top, leg_h, -leg_top), (leg_top, leg_h, leg_top), (-leg_top, leg_h, leg_top)]
    for i in range(4):
        m.add_strut(cb[i], ct[i], 0.09, 4, "wrought_iron")
        j = (i + 1) % 4
        m.add_strut(cb[i], ct[j], 0.032, 4, "wrought_iron")
        m.add_strut(cb[j], ct[i], 0.032, 4, "wrought_iron")
        m.add_strut(ct[i], ct[j], 0.08, 4, "wrought_iron")
    for dx in (-1.05, -0.52, 0.0, 0.52, 1.05):
        m.add_box(dx - 0.07, leg_h, -1.45, dx + 0.07, leg_h + 0.18, 1.45, "cedar_wood")
    m.add_prism(0.0, 0.0, 0.0, leg_h + 0.18, 0.22, 0.22, 10, "concrete_dark", smooth=True)

    tank_y0, tank_y1, tank_r = leg_h + 0.18, leg_h + 3.30, 1.56
    m.add_prism(0.0, 0.0, tank_y0, tank_y1, tank_r, tank_r, 24, "cedar_wood", smooth=False, uv_scale=0.35)
    for dy in (0.14, 0.34, 0.58, 0.86, 1.18, 1.55, 1.98, 2.46, 2.94):
        m.add_prism(0.0, 0.0, tank_y0 + dy, tank_y0 + dy + 0.038, tank_r + 0.025, tank_r + 0.025, 24, "wrought_iron", smooth=True, cap_top=False, cap_bottom=False)
    m.add_prism(0.0, 0.0, tank_y1, tank_y1 + 1.28, tank_r + 0.22, 0.06, 24, "cornice_copper_dark", smooth=False)
    m.add_prism(0.0, 0.0, tank_y1 + 1.28, tank_y1 + 1.55, 0.08, 0.03, 8, "wrought_iron")
    lx = tank_r + 0.14
    for lz in (-0.22, 0.22):
        m.add_strut((lx, 0.0, lz), (lx, tank_y1 + 0.15, lz), 0.02, 6, "wrought_iron")
    for rung in range(18):
        ry = 0.30 + rung * 0.33
        m.add_strut((lx, ry, -0.22), (lx, ry, 0.22), 0.014, 6, "wrought_iron")
    return m


def build_cornice_parapet_trim() -> MeshBuilder:
    m = MeshBuilder("cornice_parapet_trim", ground_ao_height=0.0)
    W = 4.00
    m.add_box(-W / 2, 0.0, -0.36, W / 2, 0.85, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2, 0.85, -0.40, W / 2, 0.95, 0.04, "concrete")
    m.add_box(-W / 2, 0.0, 0.0, W / 2, 0.14, 0.10, "cornice_copper_dark")
    m.add_box(-W / 2, 0.14, 0.0, W / 2, 0.50, 0.06, "cornice_copper_dark")
    m.add_box(-W / 2, 0.50, 0.0, W / 2, 0.62, 0.36, "cornice_copper_dark")
    m.add_box(-W / 2, 0.62, 0.0, W / 2, 0.78, 0.52, "cornice_copper_dark")
    m.add_box(-W / 2, 0.78, 0.0, W / 2, 0.88, 0.60, "wrought_iron")
    for i in range(7):
        bx = -W / 2 + 0.25 + i * ((W - 0.50) / 6.0)
        m.add_box(bx - 0.075, 0.14, 0.06, bx + 0.075, 0.50, 0.22, "cornice_copper_dark")
        m.add_box(bx - 0.085, 0.32, 0.22, bx + 0.085, 0.50, 0.42, "cornice_copper_dark")
        m.add_box(bx - 0.095, 0.44, 0.42, bx + 0.095, 0.52, 0.50, "wrought_iron")
    return m


KIT_BUILDERS = [
    ("brownstone_stoop", "Brownstone Stoop", "Sugar Hill / Bed-Stuy / Harlem", build_brownstone_stoop),
    ("curved_bay_window", "Curved Bow-Front Bay", "Sugar Hill / Historic Rowhouses", build_curved_bay_window),
    ("nycha_recessed_window", "NYCHA Recessed Window", "All NYCHA & Brick Walk-Ups", build_nycha_recessed_window),
    ("window_ac_unit", "Window AC Unit", "Random Facade Detail Prop", build_window_ac_unit),
    ("wrought_iron_fence", "Wrought-Iron Fence", "NYCHA & Brownstone Perimeters", build_wrought_iron_fence),
    ("bodega_storefront", "Corner Bodega Storefront", "125th / Fordham / Flatbush / Fulton", build_bodega_storefront),
    ("fire_escape_balcony", "Fire Escape Balcony", "Bronx / Harlem / BK Walk-Ups", build_fire_escape_balcony),
    ("nycha_entry_canopy", "NYCHA Lobby Canopy", "RPT / Polo Grounds / Marcy / Pink", build_nycha_entry_canopy),
    ("nyc_octagonal_streetlight", "NYC DOT Streetlight", "Curb-Snapped Citywide Prop", build_nyc_octagonal_streetlight),
    ("nyc_basketball_hoop", "NYC Playground Hoop", "Rucker Park & NYCHA Courts", build_nyc_basketball_hoop),
    ("rooftop_water_tower", "Rooftop Water Tower", "Mid-Rise & Pre-War Rooftops", build_rooftop_water_tower),
    ("cornice_parapet_trim", "Cornice & Parapet Trim", "Rowhouse & Tenement Rooflines", build_cornice_parapet_trim),
]


# ---------------------------------------------------------------------------
# Three.js r187 Outdoor Sky HDRI + Real Asphalt QA Studio
# ---------------------------------------------------------------------------

INSPECT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NYC Architectural Kit v3 — Photogrammetry PBR + Sky HDRI QA</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #141820; color: #eef2f7; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; overflow: hidden; }
  #hud {
    position: fixed; top: 12px; left: 12px; right: 12px; z-index: 10;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    background: rgba(15, 19, 26, 0.86); backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 10px 14px;
  }
  .title { font-size: 14px; font-weight: 700; letter-spacing: 0.25px; }
  .sub { font-size: 11px; color: #94a3b8; margin-top: 2px; }
  .controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  button, select {
    background: #202736; color: #eef2f7; border: 1px solid rgba(255,255,255,0.16);
    border-radius: 6px; padding: 6px 10px; font-size: 12px; cursor: pointer;
  }
  button:hover, select:hover { background: #2d364a; }
  button.active { background: #2563eb; border-color: #60a5fa; }
  #labels { position: fixed; inset: 0; pointer-events: none; z-index: 5; }
  .tag {
    position: absolute; transform: translate(-50%, -100%);
    background: rgba(12, 15, 22, 0.84); border: 1px solid rgba(255,255,255,0.16);
    border-radius: 6px; padding: 4px 8px; text-align: center; white-space: nowrap;
  }
  .tag strong { display: block; font-size: 11px; color: #f8fafc; }
  .tag span { font-size: 10px; color: #94a3b8; }
</style>
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.187.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/"
  }
}
</script>
</head>
<body>
<div id="hud">
  <div>
    <div class="title">NYC Architectural Kit v3 — Real Scanned CC0 PBR + Outdoor Sky HDRI</div>
    <div class="sub" id="status">Loading sky HDRI, asphalt ground &amp; 12 photogrammetry .glb modules...</div>
  </div>
  <div class="controls">
    <button id="btnGrid" class="active">All 12 Grid</button>
    <select id="selAsset"><option value="">Inspect Single Piece...</option></select>
    <select id="selLight">
      <option value="day">NYC Daylight (HDRI)</option>
      <option value="golden">Golden Hour</option>
      <option value="night">Night Street</option>
    </select>
    <button id="btnHuman">1.75m Player Ref</button>
    <button id="btnLabels" class="active">Labels</button>
    <button id="btnWire">Wireframe</button>
  </div>
</div>
<div id="labels"></div>

<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RGBELoader } from 'three/addons/loaders/RGBELoader.js';

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(40, innerWidth / innerHeight, 0.08, 260);
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(innerWidth, innerHeight);
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.02;
document.body.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.06;

// Load real CC0 outdoor daylight sky HDRI for realistic glass, metal & stone reflections
let skyEnv = null;
try {
  const hdrTex = await new RGBELoader().loadAsync('./studio_sky.hdr');
  hdrTex.mapping = THREE.EquirectangularReflectionMapping;
  skyEnv = hdrTex;
  scene.environment = skyEnv;
  scene.background = skyEnv;
  scene.backgroundBlurriness = 0.08;
} catch (err) {
  scene.background = new THREE.Color(0x88a4c2);
}

const hemi = new THREE.HemisphereLight(0xdbeafe, 0x3f3830, 0.45);
scene.add(hemi);
const sun = new THREE.DirectionalLight(0xfff4e2, 2.4);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.camera.near = 1;
sun.shadow.camera.far = 95;
const d = 28;
sun.shadow.camera.left = -d; sun.shadow.camera.right = d;
sun.shadow.camera.top = d; sun.shadow.camera.bottom = -d;
sun.shadow.bias = -0.0004;
scene.add(sun);

// Real scanned NYC asphalt ground plane
const texLoader = new THREE.TextureLoader();
const asphDiff = texLoader.load('./asphalt_diff.jpg');
const asphNor = texLoader.load('./asphalt_nor.jpg');
const asphArm = texLoader.load('./asphalt_arm.jpg');
asphDiff.colorSpace = THREE.SRGBColorSpace;
for (const t of [asphDiff, asphNor, asphArm]) {
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(38, 38);
}
const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(160, 160),
  new THREE.MeshStandardMaterial({
    map: asphDiff, normalMap: asphNor, roughnessMap: asphArm, aoMap: asphArm,
    roughness: 0.92, metalness: 0.04, normalScale: new THREE.Vector2(1.1, 1.1)
  })
);
floor.rotation.x = -Math.PI / 2;
floor.receiveShadow = true;
scene.add(floor);

// 1.75m GTA player height reference dummy
const humanRef = new THREE.Group();
const hMat = new THREE.MeshStandardMaterial({ color: 0x38bdf8, roughness: 0.5, transparent: true, opacity: 0.78 });
const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.22, 0.92, 6, 12), hMat);
torso.position.y = 0.90;
const head = new THREE.Mesh(new THREE.SphereGeometry(0.13, 12, 10), hMat);
head.position.y = 1.62;
humanRef.add(torso, head);
humanRef.visible = false;
scene.add(humanRef);

function applyLighting(mode) {
  if (mode === 'day') {
    if (skyEnv) { scene.background = skyEnv; scene.environment = skyEnv; }
    scene.fog = new THREE.Fog(0xaec6df, 48, 130);
    sun.color.setHex(0xfff4e2);
    sun.intensity = 2.45;
    sun.position.set(18, 28, 22);
    hemi.intensity = 0.45;
    scene.environmentIntensity = 0.95;
    renderer.toneMappingExposure = 1.00;
  } else if (mode === 'golden') {
    scene.background = new THREE.Color(0x5a474c);
    scene.fog = new THREE.Fog(0x5a474c, 40, 115);
    sun.color.setHex(0xffae62);
    sun.intensity = 3.1;
    sun.position.set(28, 10, 16);
    hemi.intensity = 0.40;
    scene.environmentIntensity = 0.55;
    renderer.toneMappingExposure = 1.05;
  } else {
    scene.background = new THREE.Color(0x090d16);
    scene.fog = new THREE.Fog(0x090d16, 36, 100);
    sun.color.setHex(0x6b8ec4);
    sun.intensity = 0.55;
    sun.position.set(-14, 22, 18);
    hemi.intensity = 0.30;
    scene.environmentIntensity = 0.22;
    renderer.toneMappingExposure = 1.18;
  }
}
applyLighting('day');

const loader = new GLTFLoader();
const entries = [];
const labelsEl = document.getElementById('labels');
const selAsset = document.getElementById('selAsset');
const btnGrid = document.getElementById('btnGrid');
const btnWire = document.getElementById('btnWire');
const btnLabels = document.getElementById('btnLabels');
const btnHuman = document.getElementById('btnHuman');
const statusEl = document.getElementById('status');
let wireframe = false, showLabels = true, showHuman = false, focusedId = null;

function setGridCamera() {
  camera.position.set(0, 14.5, 25.5);
  controls.target.set(0, 2.3, 0);
  controls.update();
}

function focusEntry(entry) {
  focusedId = entry.meta.id;
  entries.forEach(e => {
    const show = e === entry;
    e.group.visible = show;
    e.tag.style.display = (show && showLabels) ? 'block' : 'none';
  });
  const box = new THREE.Box3().setFromObject(entry.model);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const maxDim = Math.max(size.x, size.y, size.z, 1.2);
  const dist = maxDim * 1.72;
  camera.position.set(center.x + dist * 0.65, center.y + dist * 0.28, center.z + dist * 0.90);
  controls.target.copy(center);
  controls.update();
  humanRef.position.set(entry.group.position.x + Math.max(size.x * 0.5, 0.8) + 0.65, 0.08, entry.group.position.z + 0.6);
  btnGrid.classList.remove('active');
}

function showGrid() {
  focusedId = null;
  selAsset.value = '';
  entries.forEach(e => {
    e.group.visible = true;
    e.tag.style.display = showLabels ? 'block' : 'none';
  });
  humanRef.position.set(-13.5, 0, 8.5);
  btnGrid.classList.add('active');
  setGridCamera();
}

const manifest = await (await fetch('./kit_manifest.json?v=' + Date.now())).json();
const cols = 4, spacingX = 7.4, spacingZ = 7.8;

for (let i = 0; i < manifest.assets.length; i++) {
  const meta = manifest.assets[i];
  const col = i % cols;
  const row = Math.floor(i / cols);
  const gx = (col - (cols - 1) / 2) * spacingX;
  const gz = (row - 1) * spacingZ;

  const group = new THREE.Group();
  group.position.set(gx, 0, gz);

  const plinth = new THREE.Mesh(
    new THREE.BoxGeometry(5.8, 0.08, 5.8),
    new THREE.MeshStandardMaterial({ color: 0x52555a, roughness: 0.92, metalness: 0.04 })
  );
  plinth.position.y = 0.04;
  plinth.receiveShadow = true;
  group.add(plinth);

  const gltf = await loader.loadAsync('./' + meta.file + '?v=' + Date.now());
  const model = gltf.scene;
  model.position.y = 0.08;
  model.traverse(obj => {
    if (obj.isMesh) {
      obj.castShadow = true;
      obj.receiveShadow = true;
    }
  });
  group.add(model);
  scene.add(group);

  const tag = document.createElement('div');
  tag.className = 'tag';
  tag.innerHTML = `<strong>${meta.label}</strong><span>${meta.triangles} tris • ${meta.dimensions_m.join('×')}m</span>`;
  labelsEl.appendChild(tag);

  const opt = document.createElement('option');
  opt.value = meta.id;
  opt.textContent = `${meta.label} (${meta.triangles} tris)`;
  selAsset.appendChild(opt);

  entries.push({ meta, group, model, tag });
}

const totalTris = manifest.assets.reduce((s, a) => s + a.triangles, 0);
statusEl.textContent = `${entries.length} Photogrammetry PBR NYC modules • ${totalTris.toLocaleString()} tris • Cached in assets/textures_pbr/`;
setGridCamera();

btnGrid.onclick = showGrid;
document.getElementById('selLight').onchange = e => applyLighting(e.target.value);
selAsset.onchange = () => {
  if (!selAsset.value) return showGrid();
  const found = entries.find(e => e.meta.id === selAsset.value);
  if (found) focusEntry(found);
};
btnWire.onclick = () => {
  wireframe = !wireframe;
  btnWire.classList.toggle('active', wireframe);
  entries.forEach(e => e.model.traverse(o => { if (o.isMesh && o.material) o.material.wireframe = wireframe; }));
};
btnLabels.onclick = () => {
  showLabels = !showLabels;
  btnLabels.classList.toggle('active', showLabels);
  entries.forEach(e => { e.tag.style.display = (e.group.visible && showLabels) ? 'block' : 'none'; });
};
btnHuman.onclick = () => {
  showHuman = !showHuman;
  humanRef.visible = showHuman;
  btnHuman.classList.toggle('active', showHuman);
};

window.addEventListener('resize', () => {
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

const proj = new THREE.Vector3();
function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);

  for (const e of entries) {
    if (!e.group.visible || !showLabels) continue;
    proj.set(e.group.position.x, 0.08, e.group.position.z + 3.05);
    proj.project(camera);
    if (proj.z > 1) {
      e.tag.style.opacity = '0';
    } else {
      e.tag.style.opacity = '1';
      e.tag.style.left = `${(proj.x * 0.5 + 0.5) * innerWidth}px`;
      e.tag.style.top = `${(-proj.y * 0.5 + 0.5) * innerHeight}px`;
    }
  }
}
animate();
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Real Photogrammetry PBR NYC Architectural Kit v3")
    parser.add_argument("--out", default="assets/kit_of_parts", help="Output directory")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Shared CC0 PBR texture cache")
    parser.add_argument("--res", default="1k", choices=["1k", "2k"], help="Poly Haven texture resolution")
    parser.add_argument("--serve", action="store_true", help="Launch local HTTP server & open 3D QA viewer")
    parser.add_argument("--port", type=int, default=8920, help="Local preview server port")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    cache_dir = Path(args.tex_cache).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ph_tex, hdr_path = ensure_polyhaven_assets(cache_dir, res=args.res)
    mat_catalog = build_material_catalog(ph_tex, cache_dir)

    # Copy studio HDRI + asphalt ground maps into viewer directory
    if hdr_path and hdr_path.exists():
        shutil.copy2(hdr_path, out_dir / "studio_sky.hdr")
    asph_dir = cache_dir / "asphalt_07"
    shutil.copy2(asph_dir / f"diff_{args.res}.jpg", out_dir / "asphalt_diff.jpg")
    shutil.copy2(asph_dir / f"nor_gl_{args.res}.jpg", out_dir / "asphalt_nor.jpg")
    shutil.copy2(asph_dir / f"arm_{args.res}.jpg", out_dir / "asphalt_arm.jpg")

    manifest_assets = []
    print(f"Building Photogrammetry PBR NYC Kit v3 -> {out_dir}\n")
    print(f"{'ASSET ID':<28} {'TRIS':>6}  {'SIZE (W x H x D m)':<20}  {'KB':>6}  USE CASE")
    print("-" * 96)

    for asset_id, label, usage, builder_fn in KIT_BUILDERS:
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
        "schema_version": 3,
        "coordinate_system": "glTF_Y_UP_METERS",
        "pbr_source": "PolyHaven_CC0_Photogrammetry",
        "asset_count": len(manifest_assets),
        "assets": manifest_assets,
    }
    (out_dir / "kit_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "inspect_kit.html").write_text(INSPECT_HTML, encoding="utf-8")

    total_tris = sum(a["triangles"] for a in manifest_assets)
    print("-" * 96)
    print(f"Done: {len(manifest_assets)} Photogrammetry PBR .glb modules ({total_tris:,} total tris)\n")

    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
        url = f"http://127.0.0.1:{args.port}/inspect_kit.html"
        print(f"Opening Photogrammetry 3D QA studio at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped local preview server.")


if __name__ == "__main__":
    main()