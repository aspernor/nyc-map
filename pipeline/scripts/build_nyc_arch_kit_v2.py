#!/usr/bin/env python3
"""
NYC Architectural & Hybrid Shell Kit v2 + 1-Block NYC Corner Intersection QA Builder
- Builds 21 real-scale (1:1 meter, Y-up) Photogrammetry PBR .glb modules:
  * 16 pure architectural pieces (with all visual QA regressions fixed).
  * 5 hybrid architectural shells with empty Native GTA V Prop Sockets exported to
    assets/kit_of_parts/native_prop_sockets.json for direct .ymap compilation.
- Visual QA fixes included:
  * wrought_iron calibrated to matte NYC black iron ([0.018, 0.020, 0.022], metal 0.35, rough 0.56).
  * galvanized_steel & rail_steel toned down to weathered dull grey so gantries/sheds never blow out.
  * canarsie_brick_porch foundation extended to x = W/2 (2.10m) so the right porch & steps sit solidly.
  * modern_infill_balcony_bay includes left & right tempered glass side balustrade panels.
  * corner_gas_station_canopy rebuilt as a weathered corrugated NYC canopy + corner brick attendant
    booth with empty sockets for native prop_gas_pump_1a..1d, prop_bin_05a, prop_bollard_02a & sign.
  * nyc_highway_gantry_barrier, rooftop_hvac_bulkhead, nycha_campus_sign & nyc_subway_entrance
    export clean architectural shells + native GTA V prop socket coordinates.
- Generates an interactive Three.js r187 QA viewer (inspect_kit.html) with:
  * Tab 1: 21 Architectural Kits Grid + toggleable wireframe Native GTA V Prop Socket markers.
  * Tab 2: 1-Block NYC Corner Scene — assembled 4-way Harlem/Bronx intersection with crowned
    scanned asphalt, double-yellow centerlines, lane dashes, zebra crosswalks, red BUS ONLY lane,
    15cm raised concrete sidewalks, beveled granite curbs, and your buildings & sockets snapped in.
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
USER_AGENT = "NYCArchKitBuilder/2.0"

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

    hdr_path = cache_dir / f"{POLYHAVEN_HDRI}_{res}.hdr"
    if not hdr_path.exists():
        print(f"  [download] Poly Haven CC0 outdoor sky HDRI '{POLYHAVEN_HDRI}' ({res})...")
        meta = json.loads(_http_get(POLYHAVEN_API.format(asset_id=POLYHAVEN_HDRI)).decode("utf-8"))
        hdr_url = meta["hdri"][res]["hdr"]["url"]
        hdr_path.write_bytes(_http_get(hdr_url))

    print("  [ok] All 8 photogrammetry PBR texture sets + daylight sky HDRI ready.\n")
    return loaded, hdr_path


# ---------------------------------------------------------------------------
# PNG Encoder & Graphic Textures (Bodega Sign, Highway Gantry, Gas Fascia, Glass)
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


def _load_font(candidates: List[str], size: int):
    if not HAS_PIL:
        return None
    for c in candidates:
        for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
            p = Path(base) / c
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _build_bodega_sign_png(out_cache: Path) -> bytes:
    sign_path = out_cache / "custom_bodega_sign_v2.png"
    if HAS_PIL:
        W, H = 1024, 256
        img = Image.new("RGB", (W, H), (218, 174, 34))
        draw = ImageDraw.Draw(img)

        draw.rectangle([0, 0, W - 1, H - 1], fill=(122, 18, 18))
        draw.rectangle([14, 12, W - 15, H - 13], fill=(212, 170, 36))
        draw.rectangle([14, 168, W - 15, H - 13], fill=(16, 30, 62))
        draw.rectangle([14, 162, W - 15, 168], fill=(122, 18, 18))

        px = img.load()
        for y in range(H):
            vy = y / float(H)
            tube_glow = 0.88 + 0.14 * math.sin(vy * math.pi)
            edge_y = 0.78 + 0.22 * min(1.0, min(y, H - 1 - y) / 28.0)
            for x in range(W):
                edge_x = 0.82 + 0.18 * min(1.0, min(x, W - 1 - x) / 36.0)
                grime = 0.92 + 0.09 * _hash2(x // 6, y // 6, 404)
                streak = 0.88 + 0.12 * _hash2(x // 10, 0, 505) if y < 64 else 1.0
                m = tube_glow * edge_y * edge_x * grime * streak
                r, g, b = px[x, y]
                px[x, y] = (_clamp8(r * m), _clamp8(g * m), _clamp8(b * m))

        f_main = _load_font(["impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"], 74)
        f_sub = _load_font(["arialbd.ttf", "bahnschrift.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"], 31)
        f_addr = _load_font(["arialbd.ttf", "DejaVuSans-Bold.ttf"], 24)

        draw.text((34, 24), "308 ST. NICHOLAS AVE", font=f_addr, fill=(44, 28, 16))
        draw.text((W - 148, 24), "OPEN 24/7", font=f_addr, fill=(122, 18, 18))

        title = "ST. NICHOLAS GOURMET DELI"
        tb = draw.textbbox((0, 0), title, font=f_main)
        tx = (W - (tb[2] - tb[0])) // 2
        ty = 64
        draw.text((tx + 4, ty + 4), title, font=f_main, fill=(32, 18, 12))
        draw.text((tx, ty), title, font=f_main, fill=(142, 20, 18))

        sub = "HOT & COLD HEROES  •  COFFEE  •  ATM  •  LOTTO  •  COLD BEER"
        sb = draw.textbbox((0, 0), sub, font=f_sub)
        sx = (W - (sb[2] - sb[0])) // 2
        draw.text((sx + 2, 192), sub, font=f_sub, fill=(8, 14, 28))
        draw.text((sx, 190), sub, font=f_sub, fill=(230, 226, 212))

        for bx in (28, W // 2, W - 28):
            for by in (22, H - 22):
                draw.ellipse([bx - 3, by - 3, bx + 3, by + 3], fill=(48, 52, 56))

        img = img.filter(ImageFilter.GaussianBlur(radius=0.35))
        img.save(sign_path, format="PNG", optimize=True)
        return sign_path.read_bytes()

    W, H = 512, 128
    rgb = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            border = x < 8 or x >= W - 8 or y < 8 or y >= H - 8
            band = y > 82 and not border
            r, g, b = (122, 18, 18) if border else ((16, 30, 62) if band else (210, 168, 36))
            i3 = (y * W + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = r, g, b
    return encode_png_rgb(W, H, rgb)


def _build_highway_sign_png(out_cache: Path, tag: str, line1: str, line2: str) -> bytes:
    out_p = out_cache / f"highway_sign_v2_{tag}.png"
    if HAS_PIL:
        W, H = 512, 256
        img = Image.new("RGB", (W, H), (14, 78, 44))
        draw = ImageDraw.Draw(img)
        draw.rectangle([12, 12, W - 13, H - 13], outline=(224, 228, 222), width=6)

        px = img.load()
        for y in range(H):
            edge_y = 0.84 + 0.16 * min(1.0, min(y, H - 1 - y) / 24.0)
            for x in range(W):
                edge_x = 0.86 + 0.14 * min(1.0, min(x, W - 1 - x) / 30.0)
                grime = 0.92 + 0.08 * _hash2(x // 5, y // 5, 909)
                m = edge_y * edge_x * grime
                r, g, b = px[x, y]
                px[x, y] = (_clamp8(r * m), _clamp8(g * m), _clamp8(b * m))

        f1 = _load_font(["arialbd.ttf", "DejaVuSans-Bold.ttf"], 54)
        f2 = _load_font(["arialbd.ttf", "DejaVuSans-Bold.ttf"], 42)
        b1 = draw.textbbox((0, 0), line1, font=f1)
        b2 = draw.textbbox((0, 0), line2, font=f2)
        draw.text(((W - (b1[2] - b1[0])) // 2, 54), line1, font=f1, fill=(232, 236, 230))
        draw.text(((W - (b2[2] - b2[0])) // 2, 134), line2, font=f2, fill=(232, 236, 230))
        img.save(out_p, format="PNG", optimize=True)
        return out_p.read_bytes()

    W, H = 256, 128
    rgb = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            border = x < 6 or x >= W - 6 or y < 6 or y >= H - 6
            bar = 54 <= y <= 74 and 32 <= x <= W - 32
            r, g, b = (224, 228, 222) if (border or bar) else (14, 78, 44)
            i3 = (y * W + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = r, g, b
    return encode_png_rgb(W, H, rgb)


def _build_gas_fascia_png(out_cache: Path) -> bytes:
    out_p = out_cache / "gas_fascia_ron_nyc.png"
    if HAS_PIL:
        W, H = 1024, 256
        img = Image.new("RGB", (W, H), (22, 92, 46))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, W - 1, 22], fill=(34, 38, 36))
        draw.rectangle([0, H - 26, W - 1, H - 1], fill=(208, 166, 36))
        draw.rectangle([0, H - 32, W - 1, H - 26], fill=(28, 32, 30))

        px = img.load()
        for y in range(H):
            drip = 0.80 + 0.20 * min(1.0, y / 44.0)
            for x in range(W):
                rib = 0.90 + 0.10 * math.sin((x / 16.0) * math.pi * 2.0)
                seam = 0.72 if (x % 128) in (0, 1) else 1.0
                grime = 0.91 + 0.10 * _hash2(x // 6, y // 6, 717)
                m = drip * rib * seam * grime
                r, g, b = px[x, y]
                px[x, y] = (_clamp8(r * m), _clamp8(g * m), _clamp8(b * m))

        f_brand = _load_font(["impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"], 78)
        f_tag = _load_font(["arialbd.ttf", "DejaVuSans-Bold.ttf"], 30)
        title = "RON OIL  •  24 HR SERVICE"
        tb = draw.textbbox((0, 0), title, font=f_brand)
        tx = (W - (tb[2] - tb[0])) // 2
        draw.text((tx + 4, 66), title, font=f_brand, fill=(10, 32, 18))
        draw.text((tx, 62), title, font=f_brand, fill=(236, 232, 214))

        sub = "REGULAR   •   PLUS   •   PREMIUM   •   DIESEL   •   AIR / WATER"
        sb = draw.textbbox((0, 0), sub, font=f_tag)
        sx = (W - (sb[2] - sb[0])) // 2
        draw.text((sx, 168), sub, font=f_tag, fill=(232, 214, 138))

        img.save(out_p, format="PNG", optimize=True)
        return out_p.read_bytes()

    W, H = 512, 128
    rgb = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            stripe = y > H - 16
            seam = (x % 64) == 0
            r, g, b = (204, 162, 36) if stripe else ((14, 52, 26) if seam else (22, 92, 46))
            i3 = (y * W + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = r, g, b
    return encode_png_rgb(W, H, rgb)


def _build_weathered_awning_png() -> bytes:
    S = 256
    rgb = bytearray(S * S * 3)
    for y in range(S):
        vy = y / float(S)
        fade = 0.78 + 0.22 * math.sin(vy * math.pi)
        for x in range(S):
            lx = x % 64
            thin_stripe = lx in (30, 31, 32)
            weave = ((x ^ y) & 1) * 4
            grime = (0.85 + 0.18 * _hash2(x // 4, y // 4, 808)) * fade
            if thin_stripe:
                r, g, b = 168 * grime, 154 * grime, 128 * grime
            else:
                r, g, b = 96 * grime, 22 * grime, 24 * grime
            i3 = (y * S + x) * 3
            rgb[i3] = _clamp8(r + weave)
            rgb[i3 + 1] = _clamp8(g + weave)
            rgb[i3 + 2] = _clamp8(b + weave)
    return encode_png_rgb(S, S, rgb)


def _build_nyc_window_glass_png() -> bytes:
    S = 256
    rgb = bytearray(S * S * 3)
    for y in range(S):
        vy = y / float(S)
        blinds = (0.45 + 0.55 * math.sin(y * 1.15)) if (0.04 < vy < 0.36) else 0.0
        for x in range(S):
            vx = x / float(S)
            edge = max(abs(vx - 0.5) * 2.0, abs(vy - 0.5) * 2.0)
            dust = max(0.0, (edge - 0.74) / 0.26)
            room = (1.0 - abs(vx - 0.5) * 1.3) * max(0.0, 0.72 - vy)
            r = 14 + blinds * 24 + room * 16 + dust * 24
            g = 20 + blinds * 24 + room * 15 + dust * 24
            b = 26 + blinds * 22 + room * 14 + dust * 22
            i3 = (y * S + x) * 3
            rgb[i3], rgb[i3 + 1], rgb[i3 + 2] = _clamp8(r), _clamp8(g), _clamp8(b)
    return encode_png_rgb(S, S, rgb)


# ---------------------------------------------------------------------------
# Calibrated Photogrammetry PBR Material Catalog (v2 Visual QA Fixes)
# ---------------------------------------------------------------------------

def build_material_catalog(ph_tex: Dict[str, Dict[str, bytes]], cache_dir: Path) -> Dict[str, dict]:
    bodega_sign_png = _build_bodega_sign_png(cache_dir)
    sign_left_png = _build_highway_sign_png(cache_dir, "i87", "I-87 NORTH", "DEEGAN EXPWY")
    sign_right_png = _build_highway_sign_png(cache_dir, "exit7", "EXIT 7B", "MANHATTAN")
    gas_fascia_png = _build_gas_fascia_png(cache_dir)
    awning_png = _build_weathered_awning_png()
    glass_png = _build_nyc_window_glass_png()

    def ph_mat(
        tex_id: str,
        tint: List[float],
        rough_mul: float = 1.0,
        metal_mul: float = 1.0,
        normal_scale: float = 1.0,
        ao_strength: float = 0.85,
        keep_albedo: bool = True,
    ) -> dict:
        t = ph_tex[tex_id]
        out: dict = {
            "normal": t["normal"],
            "orm": t["orm"],
            "mime": t["mime"],
            "baseColorFactor": tint,
            "roughnessFactor": rough_mul,
            "metallicFactor": metal_mul,
            "normal_scale": normal_scale,
            "ao_strength": ao_strength,
        }
        if keep_albedo:
            out["albedo"] = t["albedo"]
        return out

    return {
        # Masonry & concrete
        "brick_nycha": ph_mat("red_brick", [0.82, 0.76, 0.74, 1.0], 0.98, 0.0, 1.15, keep_albedo=True),
        "brownstone": ph_mat("plastered_wall", [0.29, 0.165, 0.125, 1.0], 0.95, 0.0, 0.70, keep_albedo=True),
        "brownstone_dark": ph_mat("plastered_wall", [0.19, 0.105, 0.080, 1.0], 0.98, 0.0, 0.80, keep_albedo=True),
        "limestone": ph_mat("plastered_wall", [0.74, 0.71, 0.64, 1.0], 0.92, 0.0, 0.55, keep_albedo=True),
        "concrete": ph_mat("concrete_slab_wall", [0.60, 0.59, 0.56, 1.0], 0.96, 0.0, 0.85, keep_albedo=True),
        "concrete_dark": ph_mat("concrete_slab_wall", [0.28, 0.28, 0.27, 1.0], 0.98, 0.0, 0.95, keep_albedo=True),

        # QA FIX 1: Matte painted NYC black wrought iron (no longer shiny silver!)
        "wrought_iron": ph_mat("rusty_metal_04", [0.018, 0.020, 0.022, 1.0], 0.56, 0.35, 0.65, keep_albedo=False),

        # QA FIX 2: Weathered dull grey galvanized/rail steel (never blows out to white)
        "galvanized_steel": ph_mat("blue_metal_plate", [0.24, 0.25, 0.27, 1.0], 0.64, 0.65, 0.55, keep_albedo=False),
        "rail_steel": ph_mat("rusty_metal_04", [0.30, 0.32, 0.34, 1.0], 0.52, 0.70, 0.50, keep_albedo=False),
        "aluminum": ph_mat("blue_metal_plate", [0.38, 0.40, 0.42, 1.0], 0.46, 0.78, 0.35, keep_albedo=False),
        "dot_bronze_steel": ph_mat("rusty_metal_04", [0.16, 0.15, 0.14, 1.0], 0.64, 0.75, 0.65, keep_albedo=False),
        "cornice_copper_dark": ph_mat("rusty_metal_04", [0.10, 0.145, 0.138, 1.0], 0.74, 0.65, 0.75, keep_albedo=False),
        "window_frame": ph_mat("blue_metal_plate", [0.04, 0.043, 0.048, 1.0], 0.58, 0.38, 0.40, keep_albedo=False),
        "corrugated_steel": ph_mat("corrugated_iron", [0.46, 0.48, 0.50, 1.0], 0.66, 0.78, 1.20, keep_albedo=True),
        "cedar_wood": ph_mat("wood_plank_wall", [0.80, 0.74, 0.68, 1.0], 0.95, 0.0, 1.10, keep_albedo=True),

        # Transit, neighborhood & gas station architectural materials
        "subway_green": ph_mat("rusty_metal_04", [0.020, 0.080, 0.048, 1.0], 0.56, 0.60, 0.60, keep_albedo=False),
        "shed_green": ph_mat("wood_plank_wall", [0.022, 0.072, 0.034, 1.0], 0.88, 0.05, 0.65, keep_albedo=False),
        "el_steel": ph_mat("rusty_metal_04", [0.13, 0.155, 0.145, 1.0], 0.70, 0.78, 0.85, keep_albedo=True),
        "signal_yellow": ph_mat("blue_metal_plate", [0.76, 0.40, 0.01, 1.0], 0.44, 0.25, 0.40, keep_albedo=False),
        "sign_green": ph_mat("blue_metal_plate", [0.012, 0.10, 0.040, 1.0], 0.46, 0.20, 0.25, keep_albedo=False),
        "white_railing": ph_mat("blue_metal_plate", [0.54, 0.54, 0.52, 1.0], 0.54, 0.30, 0.30, keep_albedo=False),
        "roof_shingle": ph_mat("asphalt_07", [0.15, 0.15, 0.16, 1.0], 0.92, 0.0, 1.15, keep_albedo=True),
        "bus_blue": ph_mat("blue_metal_plate", [0.018, 0.070, 0.20, 1.0], 0.42, 0.25, 0.25, keep_albedo=False),
        "backboard_white": ph_mat("blue_metal_plate", [0.62, 0.62, 0.59, 1.0], 0.58, 0.15, 0.40, keep_albedo=False),

        "vinyl_siding_teal": ph_mat("corrugated_iron", [0.055, 0.125, 0.120, 1.0], 0.70, 0.05, 0.55, keep_albedo=False),
        "modern_panel_dark": ph_mat("concrete_slab_wall", [0.075, 0.082, 0.095, 1.0], 0.50, 0.42, 0.45, keep_albedo=False),
        "fieldstone": ph_mat("concrete_slab_wall", [0.40, 0.39, 0.36, 1.0], 0.95, 0.0, 1.35, keep_albedo=True),
        "highway_green": ph_mat("blue_metal_plate", [0.010, 0.090, 0.036, 1.0], 0.42, 0.20, 0.25, keep_albedo=False),
        "safety_orange": ph_mat("blue_metal_plate", [0.76, 0.13, 0.01, 1.0], 0.48, 0.10, 0.30, keep_albedo=False),
        "gas_green": ph_mat("corrugated_iron", [0.016, 0.105, 0.042, 1.0], 0.58, 0.45, 0.85, keep_albedo=False),
        "gas_trim_yellow": ph_mat("blue_metal_plate", [0.68, 0.46, 0.02, 1.0], 0.48, 0.25, 0.35, keep_albedo=False),
        "white_trim": ph_mat("blue_metal_plate", [0.54, 0.54, 0.52, 1.0], 0.54, 0.15, 0.25, keep_albedo=False),

        "window_glass": {
            "albedo": glass_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.07,
            "metallicFactor": 0.18,
        },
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
        "bodega_sign": {
            "albedo": bodega_sign_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.30,
            "metallicFactor": 0.04,
            "emissive_albedo": True,
            "emissiveFactor": [0.22, 0.20, 0.16],
        },
        "gas_fascia_sign": {
            "albedo": gas_fascia_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.46,
            "metallicFactor": 0.20,
        },
        "gantry_sign_left": {
            "albedo": sign_left_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.36,
            "metallicFactor": 0.15,
        },
        "gantry_sign_right": {
            "albedo": sign_right_png,
            "mime": "image/png",
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "roughnessFactor": 0.36,
            "metallicFactor": 0.15,
        },
        "globe_green": {
            "baseColorFactor": [0.08, 0.56, 0.28, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.18,
            "emissiveFactor": [0.10, 0.68, 0.32],
        },
        "led_emissive": {
            "baseColorFactor": [0.95, 0.92, 0.85, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.20,
            "emissiveFactor": [0.90, 0.86, 0.74],
        },
    }


# ---------------------------------------------------------------------------
# glTF 2.0 (.glb) Builder + Native GTA V Prop Socket Registry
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
        self.sockets: List[dict] = []

    def add_socket(
        self,
        archetype: str,
        pos: Vec3,
        rot_deg: float = 0.0,
        size: Vec3 = (0.7, 1.8, 0.7),
        note: str = "",
    ) -> None:
        """Registers an empty Native GTA V prop placement socket in local module space (meters, Y-up)."""
        self.sockets.append({
            "archetype": archetype,
            "local_pos": [round(pos[0], 3), round(pos[1], 3), round(pos[2], 3)],
            "rot_z_deg": round(rot_deg, 1),
            "bbox_m": [round(size[0], 2), round(size[1], 2), round(size[2], 2)],
            "note": note,
        })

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
        uv_rot90: bool = False,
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
                raw_uvs = [(p[0] * uv_scale, p[2] * uv_scale) for p in pts]
            elif ax >= az:
                s = -1.0 if fn[0] > 0 else 1.0
                raw_uvs = [(s * p[2] * uv_scale, -p[1] * uv_scale) for p in pts]
            else:
                s = 1.0 if fn[2] >= 0 else -1.0
                raw_uvs = [(s * p[0] * uv_scale, -p[1] * uv_scale) for p in pts]
            if uv_rot90:
                raw_uvs = [(-v, u) for (u, v) in raw_uvs]
            uvs = tuple(raw_uvs)  # type: ignore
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
        uv_rot90: bool = False,
        ao: float = 1.0,
    ) -> None:
        uv_a = (uvs[0], uvs[1], uvs[2]) if uvs else None
        uv_b = (uvs[0], uvs[2], uvs[3]) if uvs else None
        self.add_tri(p0, p1, p2, mat, n0, n1, n2, uv_a, uv_scale, uv_rot90, ao)
        self.add_tri(p0, p2, p3, mat, n0, n2, n3, uv_b, uv_scale, uv_rot90, ao)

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
        uv_rot90: bool = False,
        ao: float = 1.0,
    ) -> None:
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
        z0, z1 = min(z0, z1), max(z0, z1)
        if (x1 - x0) < 1e-6 or (y1 - y0) < 1e-6 or (z1 - z0) < 1e-6:
            return
        self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)
        self.add_quad((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)
        self.add_quad((x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)
        self.add_quad((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)
        self.add_quad((x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)
        self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), mat, uv_scale=uv_scale, uv_rot90=uv_rot90, ao=ao)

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
        uv_rot90: bool = False,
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
            if uv_rot90:
                uvs = ((-v0, u0), (-v0, u1), (-v1, u1), (-v1, u0))
            else:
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
            "asset": {"version": "2.0", "generator": "NYC-Arch-Kit-v2 PBR Builder"},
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
# 16 Pure Architectural Kits (With QA Regressions Fixed)
# ---------------------------------------------------------------------------

def build_brownstone_stoop() -> MeshBuilder:
    m = MeshBuilder("brownstone_stoop")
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
    R, H, recess, slices = 1.50, 3.30, 0.22, 24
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

        span_n = float(s1 - s0)
        for si in range(s0, s1):
            ia0 = a_min + (a_max - a_min) * (si / slices)
            ia1 = a_min + (a_max - a_min) * ((si + 1) / slices)
            t0, t1 = (si - s0) / span_n, (si + 1 - s0) / span_n
            cb0 = (gl_bl[0] + (gl_br[0] - gl_bl[0]) * t0, 0.86, gl_bl[2] + (gl_br[2] - gl_bl[2]) * t0)
            cb1 = (gl_bl[0] + (gl_br[0] - gl_bl[0]) * t1, 0.86, gl_bl[2] + (gl_br[2] - gl_bl[2]) * t1)
            ct0 = (gl_tl[0] + (gl_tr[0] - gl_tl[0]) * t0, 2.55, gl_tl[2] + (gl_tr[2] - gl_tl[2]) * t0)
            ct1 = (gl_tl[0] + (gl_tr[0] - gl_tl[0]) * t1, 2.55, gl_tl[2] + (gl_tr[2] - gl_tl[2]) * t1)
            m.add_quad(arc_pt(Rs, ia0, 0.86), arc_pt(Rs, ia1, 0.86), cb1, cb0, "brownstone_dark", ao=0.88)
            m.add_quad(ct0, ct1, arc_pt(Rs, ia1, 2.55), arc_pt(Rs, ia0, 2.55), "brownstone_dark", ao=0.62)

        m.add_quad(arc_pt(R, a0, 0.86), gl_bl, gl_tl, arc_pt(R, a0, 2.55), "brownstone_dark", ao=0.66)
        m.add_quad(gl_br, arc_pt(R, a1, 0.86), arc_pt(R, a1, 2.55), gl_tr, "brownstone_dark", ao=0.66)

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
    w, d = 1.24, 0.22
    m.add_box(-0.92, 0.0, 0.0, 0.92, 0.23, d, "brick_nycha", uv_scale=0.58)
    m.add_box(-0.92, 2.20, 0.0, 0.92, 2.44, d, "brick_nycha", uv_scale=0.58)
    m.add_box(-0.92, 0.23, 0.0, -w / 2 - 0.09, 2.20, d, "brick_nycha", uv_scale=0.58)
    m.add_box(w / 2 + 0.09, 0.23, 0.0, 0.92, 2.20, d, "brick_nycha", uv_scale=0.58)
    m.add_box(-w / 2 - 0.09, 0.32, 0.0, -w / 2, 2.04, d, "brick_nycha", uv_scale=0.58)
    m.add_box(w / 2, 0.32, 0.0, w / 2 + 0.09, 2.04, d, "brick_nycha", uv_scale=0.58)

    m.add_box(-w / 2 - 0.09, 0.23, 0.0, w / 2 + 0.09, 0.32, d + 0.09, "concrete")
    m.add_box(-w / 2 - 0.09, 2.04, 0.0, w / 2 + 0.09, 2.20, d + 0.05, "concrete")

    m.add_quad((-w / 2, 0.32, 0.05), (w / 2, 0.32, 0.05), (w / 2, 2.04, 0.05), (-w / 2, 2.04, 0.05), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.82)
    m.add_box(-w / 2, 0.32, 0.0, w / 2, 2.04, 0.04, "concrete_dark", ao=0.55)

    ft = 0.055
    m.add_box(-w / 2, 0.32, 0.05, -w / 2 + ft, 2.04, 0.12, "window_frame", ao=0.72)
    m.add_box(w / 2 - ft, 0.32, 0.05, w / 2, 2.04, 0.12, "window_frame", ao=0.72)
    m.add_box(-w / 2, 0.32, 0.05, w / 2, 0.32 + ft, 0.12, "window_frame", ao=0.72)
    m.add_box(-w / 2, 2.04 - ft, 0.05, w / 2, 2.04, 0.12, "window_frame", ao=0.68)
    m.add_box(-w / 2, 1.15, 0.06, w / 2, 1.21, 0.13, "window_frame", ao=0.78)
    m.add_box(-0.018, 0.32, 0.06, 0.018, 2.04, 0.10, "window_frame", ao=0.78)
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
    W, pier_top, fascia_top = 4.40, 2.75, 3.74

    m.add_box(-W / 2, 0.0, -0.38, -W / 2 + 0.36, pier_top, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(W / 2 - 0.36, 0.0, -0.38, W / 2, pier_top, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2, pier_top, -0.38, W / 2, fascia_top, 0.02, "limestone", uv_scale=0.45)
    m.add_box(-W / 2 - 0.03, fascia_top, -0.40, W / 2 + 0.03, fascia_top + 0.11, 0.09, "concrete")

    m.add_box(-W / 2 + 0.36, 0.0, -0.38, W / 2 - 0.36, 0.04, 0.04, "concrete")
    m.add_box(-W / 2 + 0.38, 0.0, 0.06, -0.32, 0.045, 1.05, "dot_bronze_steel")
    m.add_box(-1.12, 0.045, 0.08, -1.06, 0.058, 1.03, "wrought_iron")

    m.add_box(-W / 2 + 0.36, 0.04, -0.34, 0.70, 0.60, -0.14, "concrete_dark", ao=0.80)
    m.add_quad((-W / 2 + 0.38, 0.60, -0.24), (0.68, 0.60, -0.24), (0.68, 2.46, -0.24), (-W / 2 + 0.38, 2.46, -0.24), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.75)
    m.add_box(-W / 2 + 0.36, 0.60, -0.36, 0.70, 2.46, -0.28, "concrete_dark", ao=0.50)

    for mx in (-W / 2 + 0.39, -0.60, 0.70, 1.81):
        m.add_box(mx - 0.032, 0.04, -0.28, mx + 0.032, 2.54, -0.18, "aluminum")
    m.add_box(-W / 2 + 0.36, 2.46, -0.28, W / 2 - 0.36, 2.54, -0.18, "aluminum")
    m.add_box(-W / 2 + 0.36, 2.54, -0.34, W / 2 - 0.36, pier_top, -0.20, "concrete_dark", ao=0.65)

    m.add_box(0.75, 0.04, -0.29, 1.76, 0.32, -0.23, "aluminum")
    m.add_quad((0.76, 0.32, -0.25), (1.75, 0.32, -0.25), (1.75, 2.28, -0.25), (0.76, 2.28, -0.25), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.72)
    m.add_box(0.75, 0.32, -0.34, 1.76, 2.28, -0.28, "concrete_dark", ao=0.50)
    m.add_box(0.75, 2.26, -0.29, 1.76, 2.34, -0.22, "aluminum")
    m.add_box(0.84, 0.94, -0.22, 0.89, 1.28, -0.14, "aluminum")

    m.add_box(-W / 2 + 0.36, 2.48, -0.10, W / 2 - 0.36, 2.75, 0.16, "galvanized_steel")
    m.add_box(-W / 2 + 0.38, 1.96, -0.03, 0.68, 2.48, 0.03, "corrugated_steel", uv_scale=0.85)

    aw_w = W - 0.54
    p_tl, p_tr = (-aw_w / 2, 2.84, 0.025), (aw_w / 2, 2.84, 0.025)
    p_bl, p_br = (-aw_w / 2, 2.28, 1.12), (aw_w / 2, 2.28, 1.12)
    m.add_quad(p_bl, p_br, p_tr, p_tl, "awning_burgundy", uvs=((0, 1), (2.0, 1), (2.0, 0), (0, 0)))
    m.add_quad(p_tl, p_tr, p_br, p_bl, "concrete_dark", ao=0.65)
    m.add_tri((-aw_w / 2, 2.28, 0.025), (-aw_w / 2, 2.28, 1.12), (-aw_w / 2, 2.84, 0.025), "awning_burgundy")
    m.add_tri((aw_w / 2, 2.28, 1.12), (aw_w / 2, 2.28, 0.025), (aw_w / 2, 2.84, 0.025), "awning_burgundy")
    m.add_quad((-aw_w / 2, 2.06, 1.125), (aw_w / 2, 2.06, 1.125), (aw_w / 2, 2.28, 1.125), (-aw_w / 2, 2.28, 1.125), "awning_burgundy", uvs=((0, 1), (2.0, 1), (2.0, 0.8), (0, 0.8)))
    m.add_box(-aw_w / 2, 2.06, 1.09, aw_w / 2, 2.28, 1.12, "concrete_dark")

    m.add_box(-aw_w / 2, 2.94, 0.025, aw_w / 2, 3.66, 0.16, "window_frame")
    m.add_quad(
        (-aw_w / 2 + 0.05, 2.99, 0.165), (aw_w / 2 - 0.05, 2.99, 0.165),
        (aw_w / 2 - 0.05, 3.61, 0.165), (-aw_w / 2 + 0.05, 3.61, 0.165),
        "bodega_sign", uvs=((0, 1), (1, 1), (1, 0), (0, 0))
    )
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


def build_nyc_sidewalk_shed() -> MeshBuilder:
    m = MeshBuilder("nyc_sidewalk_shed")
    L, W, clear_h = 4.80, 2.70, 2.78
    xs = (-L / 2 + 0.18, 0.0, L / 2 - 0.18)
    zs = (-W / 2 + 0.16, W / 2 - 0.16)

    for x in xs:
        for z in zs:
            m.add_box(x - 0.14, 0.0, z - 0.14, x + 0.14, 0.06, z + 0.14, "cedar_wood")
            m.add_prism(x, z, 0.06, clear_h, 0.055, 0.055, 8, "galvanized_steel", smooth=True)
            m.add_prism(x, z, 0.06, 1.25, 0.064, 0.064, 8, "shed_green", smooth=True)
        m.add_box(x - 0.07, clear_h, -W / 2, x + 0.07, clear_h + 0.18, W / 2, "galvanized_steel")

    for z in zs:
        m.add_box(-L / 2, clear_h - 0.10, z - 0.05, L / 2, clear_h + 0.04, z + 0.05, "galvanized_steel")
    for seg_x0, seg_x1 in ((xs[0], xs[1]), (xs[1], xs[2])):
        m.add_strut((seg_x0, 1.55, zs[1]), (seg_x1, clear_h - 0.12, zs[1]), 0.022, 6, "galvanized_steel")
        m.add_strut((seg_x1, 1.55, zs[1]), (seg_x0, clear_h - 0.12, zs[1]), 0.022, 6, "galvanized_steel")

    m.add_box(-L / 2, clear_h + 0.18, -W / 2, L / 2, clear_h + 0.28, W / 2, "corrugated_steel")
    m.add_box(-L / 2, clear_h + 0.16, W / 2 - 0.05, L / 2, clear_h + 1.18, W / 2 + 0.04, "shed_green")
    m.add_box(-L / 2, clear_h + 1.14, W / 2 - 0.08, L / 2, clear_h + 1.22, W / 2 + 0.07, "cedar_wood")
    for x in (-L / 2, L / 2 - 0.06):
        m.add_box(x, clear_h + 0.18, -W / 2, x + 0.06, clear_h + 1.18, W / 2, "shed_green")

    for lx in (-1.20, 1.20):
        m.add_box(lx - 0.28, clear_h + 0.10, -0.10, lx + 0.28, clear_h + 0.18, 0.10, "window_frame")
        m.add_box(lx - 0.24, clear_h + 0.07, -0.07, lx + 0.24, clear_h + 0.11, 0.07, "led_emissive")
    return m


def build_elevated_subway_bent() -> MeshBuilder:
    m = MeshBuilder("elevated_subway_bent")
    span_z, col_x, clear_y = 8.00, 3.20, 4.95

    for sx in (-col_x, col_x):
        m.add_prism(sx, 0.0, 0.0, 0.65, 0.52, 0.42, 8, "concrete_dark", rot_offset=math.pi / 8)
        m.add_box(sx - 0.24, 0.65, -0.24, sx + 0.24, clear_y + 0.95, -0.15, "el_steel")
        m.add_box(sx - 0.24, 0.65, 0.15, sx + 0.24, clear_y + 0.95, 0.24, "el_steel")
        m.add_box(sx - 0.06, 0.65, -0.15, sx + 0.06, clear_y + 0.95, 0.15, "el_steel")
        m.add_strut((sx, clear_y - 1.15, 0.0), (sx - (1.15 if sx > 0 else -1.15), clear_y, 0.0), 0.11, 6, "el_steel")
        m.add_strut((sx, clear_y - 0.95, 0.0), (sx, clear_y, 1.05), 0.09, 6, "el_steel")
        m.add_strut((sx, clear_y - 0.95, 0.0), (sx, clear_y, -1.05), 0.09, 6, "el_steel")

    m.add_box(-col_x - 0.55, clear_y, -0.22, col_x + 0.55, clear_y + 0.98, 0.22, "el_steel")
    m.add_box(-col_x - 0.58, clear_y - 0.06, -0.28, col_x + 0.58, clear_y + 0.04, 0.28, "el_steel")
    m.add_box(-col_x - 0.58, clear_y + 0.94, -0.28, col_x + 0.58, clear_y + 1.04, 0.28, "el_steel")

    for gx in (-2.55, -0.85, 0.85, 2.55):
        m.add_box(gx - 0.12, clear_y + 0.12, -span_z / 2, gx + 0.12, clear_y + 0.92, span_z / 2, "el_steel")

    deck_y = clear_y + 1.04
    for i in range(16):
        tz = -span_z / 2 + 0.25 + i * (span_z / 16.0)
        m.add_box(-3.65, deck_y, tz - 0.10, 3.65, deck_y + 0.15, tz + 0.10, "cedar_wood")
    for track_cx in (-1.70, 1.70):
        for dr in (-0.72, 0.72):
            m.add_box(track_cx + dr - 0.04, deck_y + 0.15, -span_z / 2, track_cx + dr + 0.04, deck_y + 0.28, span_z / 2, "rail_steel")
    for side in (-3.65, 3.65):
        m.add_box(side - 0.03, deck_y + 1.02, -span_z / 2, side + 0.03, deck_y + 1.08, span_z / 2, "el_steel")
        m.add_box(side - 0.025, deck_y + 0.55, -span_z / 2, side + 0.025, deck_y + 0.60, span_z / 2, "el_steel")
        for pi in range(5):
            pz = -span_z / 2 + 0.20 + pi * ((span_z - 0.40) / 4.0)
            m.add_box(side - 0.03, deck_y + 0.15, pz - 0.03, side + 0.03, deck_y + 1.08, pz + 0.03, "el_steel")
    return m


def build_canarsie_brick_porch() -> MeshBuilder:
    m = MeshBuilder("canarsie_brick_porch")
    W, D, porch_h = 4.20, 2.25, 1.65
    # QA FIX 3: Full-width ground foundation block (-W/2 -> +W/2) so right porch & steps sit solidly on ground!
    m.add_box(-W / 2, 0.0, -0.35, W / 2, porch_h - 0.18, D - 0.85, "concrete")
    m.add_box(-1.72, 0.02, D - 0.86, -0.96, 1.44, D - 0.80, "white_railing")
    m.add_quad((-0.74, 0.56, D - 0.83), (-0.10, 0.56, D - 0.83), (-0.10, 1.32, D - 0.83), (-0.74, 1.32, D - 0.83), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_box(-0.78, 0.52, D - 0.85, -0.06, 0.58, D - 0.78, "window_frame")

    # Raised brick porch slab & overhanging concrete coping
    m.add_box(-W / 2, porch_h - 0.18, -0.35, W / 2, porch_h, D - 0.85, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2 - 0.04, porch_h, -0.35, W / 2 + 0.04, porch_h + 0.07, D - 0.80, "concrete")

    sx0, sx1 = 0.28, W / 2 - 0.18
    for i in range(8):
        y_top = porch_h - i * (porch_h / 8.0)
        za = (D - 0.82) + i * 0.27
        zb = za + 0.27
        m.add_box(sx0, 0.0, za, sx1, y_top, zb, "brick_nycha", uv_scale=0.58)
        m.add_box(sx0 - 0.02, y_top - 0.035, zb - 0.02, sx1 + 0.02, y_top + 0.008, zb + 0.02, "concrete")
    z_end = (D - 0.82) + 8 * 0.27
    m.add_box(sx0 - 0.16, 0.0, D - 0.82, sx0, 0.72, z_end, "brick_nycha", uv_scale=0.58)
    m.add_box(sx1, 0.0, D - 0.82, sx1 + 0.16, 0.72, z_end, "brick_nycha", uv_scale=0.58)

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

    m.add_box(-W / 2, porch_h, -0.35, W / 2, 4.40, 0.02, "brick_nycha", uv_scale=0.58)
    m.add_box(0.42, porch_h + 0.04, -0.02, 1.34, porch_h + 2.15, 0.08, "white_railing")
    m.add_quad((0.54, porch_h + 1.05, 0.09), (1.22, porch_h + 1.05, 0.09), (1.22, porch_h + 1.98, 0.09), (0.54, porch_h + 1.98, 0.09), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((-1.58, porch_h + 0.72, 0.06), (-0.28, porch_h + 0.72, 0.06), (-0.28, porch_h + 2.02, 0.06), (-1.58, porch_h + 2.02, 0.06), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_box(-1.62, porch_h + 0.66, 0.02, -0.24, porch_h + 0.74, 0.14, "white_railing")
    m.add_sloped_prism(-W / 2 - 0.10, W / 2 + 0.10, 0.0, D - 0.68, 4.35, 3.88, 4.52, 4.02, "roof_shingle")
    m.add_box(-W / 2 - 0.12, 3.82, D - 0.72, W / 2 + 0.12, 3.94, D - 0.64, "white_railing")
    for cx in (-W / 2 + 0.12, 0.24, W / 2 - 0.12):
        m.add_box(cx - 0.045, porch_h + 0.07, D - 0.88, cx + 0.045, 3.88, D - 0.80, "white_railing")
    return m


def build_detached_gable_house_front() -> MeshBuilder:
    m = MeshBuilder("detached_gable_house_front")
    W, base_h, wall_h, peak_h = 5.40, 0.95, 5.75, 7.65
    m.add_box(-W / 2, 0.0, -0.35, W / 2, base_h, 0.05, "concrete")
    m.add_box(-W / 2, base_h, -0.35, W / 2, wall_h, 0.02, "vinyl_siding_teal", uv_scale=0.55, uv_rot90=True)
    for sx in (-W / 2, W / 2 - 0.12):
        m.add_box(sx, base_h, -0.02, sx + 0.12, wall_h, 0.06, "white_trim")
    m.add_tri((-W / 2, wall_h, 0.02), (W / 2, wall_h, 0.02), (0.0, peak_h, 0.02), "vinyl_siding_teal", uv_scale=0.55, uv_rot90=True)
    m.add_tri((W / 2, wall_h, -0.35), (-W / 2, wall_h, -0.35), (0.0, peak_h, -0.35), "vinyl_siding_teal", uv_scale=0.55, uv_rot90=True)
    m.add_quad((-W / 2 - 0.35, wall_h - 0.18, 0.38), (0.0, peak_h + 0.12, 0.38), (0.0, peak_h + 0.12, -0.45), (-W / 2 - 0.35, wall_h - 0.18, -0.45), "roof_shingle")
    m.add_quad((0.0, peak_h + 0.12, 0.38), (W / 2 + 0.35, wall_h - 0.18, 0.38), (W / 2 + 0.35, wall_h - 0.18, -0.45), (0.0, peak_h + 0.12, -0.45), "roof_shingle")
    m.add_strut((-W / 2 - 0.35, wall_h - 0.20, 0.38), (0.0, peak_h + 0.10, 0.38), 0.07, 4, "white_trim")
    m.add_strut((0.0, peak_h + 0.10, 0.38), (W / 2 + 0.35, wall_h - 0.20, 0.38), 0.07, 4, "white_trim")

    for wx0, wx1, wy0, wy1 in (
        (-1.85, -0.75, 3.65, 5.15), (-0.65, 0.65, 3.65, 5.15), (0.75, 1.85, 3.65, 5.15),
        (-0.55, 0.55, 6.05, 6.90), (0.25, 1.85, 1.55, 2.95),
    ):
        m.add_box(wx0 - 0.07, wy0 - 0.07, 0.01, wx1 + 0.07, wy1 + 0.07, 0.07, "white_trim")
        m.add_quad((wx0, wy0, 0.075), (wx1, wy0, 0.075), (wx1, wy1, 0.075), (wx0, wy1, 0.075), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
        m.add_box(wx0, (wy0 + wy1) * 0.5 - 0.025, 0.07, wx1, (wy0 + wy1) * 0.5 + 0.025, 0.09, "white_trim")
    m.add_box(-1.85, base_h + 0.02, 0.01, -0.85, base_h + 2.12, 0.08, "white_trim")
    m.add_box(-1.76, base_h + 0.06, 0.04, -0.94, base_h + 2.04, 0.10, "window_frame")

    pd = 1.65
    m.add_box(-W / 2, 0.0, 0.05, W / 2, base_h, pd, "concrete")
    for s in range(4):
        sy = base_h - s * (base_h / 4.0)
        sz0 = pd + s * 0.28
        m.add_box(-2.05, 0.0, sz0, -0.65, sy, sz0 + 0.28, "concrete")
    for rx in (-2.05, -0.65):
        m.add_strut((rx, base_h + 0.85, pd), (rx, 0.85, pd + 1.12), 0.018, 6, "wrought_iron")
        m.add_strut((rx, 0.0, pd + 1.12), (rx, 0.85, pd + 1.12), 0.02, 6, "wrought_iron")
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
    W = 4.80
    pier_xs = (-W / 2 + 0.22, -0.55, W / 2 - 0.22)
    for px in pier_xs:
        m.add_box(px - 0.22, 0.0, -0.22, px + 0.22, 1.52, 0.22, "brick_nycha", uv_scale=0.58)
        m.add_box(px - 0.27, 1.52, -0.27, px + 0.27, 1.62, 0.27, "limestone")
        m.add_prism(px, 0.0, 1.62, 1.78, 0.26, 0.04, 4, "limestone", rot_offset=math.pi / 4)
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
    mid_x = (pier_xs[1] + pier_xs[2]) * 0.5
    add_arched_gate_panel(pier_xs[1] + 0.24, mid_x - 0.03, 0.08, 1.24, 0.42, 9)
    add_arched_gate_panel(mid_x + 0.03, pier_xs[2] - 0.24, 0.08, 1.24, 0.42, 9)
    return m


def build_modern_infill_balcony_bay() -> MeshBuilder:
    m = MeshBuilder("modern_infill_balcony_bay", ground_ao_height=0.0)
    W, H = 4.40, 3.20
    m.add_box(-W / 2, 0.0, -0.24, -1.65, H, 0.0, "modern_panel_dark")
    m.add_box(1.65, 0.0, -0.24, W / 2, H, 0.0, "modern_panel_dark")
    m.add_box(-1.65, 0.0, -0.24, 1.65, 0.22, 0.0, "modern_panel_dark")
    m.add_box(-1.65, 2.58, -0.24, 1.65, H, 0.0, "modern_panel_dark")
    m.add_quad((-1.65, 0.22, -0.14), (1.65, 0.22, -0.14), (1.65, 2.58, -0.14), (-1.65, 2.58, -0.14), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_box(-1.65, 0.22, -0.24, 1.65, 2.58, -0.20, "concrete_dark", ao=0.55)
    for mx in (-1.62, -0.55, 0.55, 1.62):
        m.add_box(mx - 0.035, 0.22, -0.16, mx + 0.035, 2.58, -0.07, "window_frame")
    m.add_box(-1.65, 2.52, -0.16, 1.65, 2.58, -0.07, "window_frame")

    bw, bd = 3.50, 1.25
    m.add_box(-bw / 2, 0.0, 0.0, bw / 2, 0.20, bd, "concrete")
    m.add_box(-bw / 2 - 0.03, 0.0, bd - 0.05, bw / 2 + 0.03, 0.22, bd + 0.03, "modern_panel_dark")
    rh = 1.22
    m.add_box(-bw / 2, rh - 0.035, bd - 0.04, bw / 2, rh, bd + 0.01, "window_frame")
    m.add_box(-bw / 2, rh - 0.035, 0.0, -bw / 2 + 0.04, rh, bd, "window_frame")
    m.add_box(bw / 2 - 0.04, rh - 0.035, 0.0, bw / 2, rh, bd, "window_frame")
    for px in (-bw / 2 + 0.02, -0.60, 0.60, bw / 2 - 0.02):
        m.add_box(px - 0.02, 0.20, bd - 0.035, px + 0.02, rh, bd, "window_frame")
    # Front tempered glass balustrade (double-sided)
    m.add_quad((-bw / 2 + 0.04, 0.24, bd - 0.02), (bw / 2 - 0.04, 0.24, bd - 0.02), (bw / 2 - 0.04, rh - 0.04, bd - 0.02), (-bw / 2 + 0.04, rh - 0.04, bd - 0.02), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((bw / 2 - 0.04, 0.24, bd - 0.025), (-bw / 2 + 0.04, 0.24, bd - 0.025), (-bw / 2 + 0.04, rh - 0.04, bd - 0.025), (bw / 2 - 0.04, rh - 0.04, bd - 0.025), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    # QA FIX 4: Left & right tempered glass side panels beneath the side handrails
    lx = -bw / 2 + 0.02
    rx = bw / 2 - 0.02
    m.add_quad((lx, 0.22, 0.04), (lx, 0.22, bd - 0.04), (lx, rh - 0.04, bd - 0.04), (lx, rh - 0.04, 0.04), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((lx + 0.006, 0.22, bd - 0.04), (lx + 0.006, 0.22, 0.04), (lx + 0.006, rh - 0.04, 0.04), (lx + 0.006, rh - 0.04, bd - 0.04), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((rx, 0.22, bd - 0.04), (rx, 0.22, 0.04), (rx, rh - 0.04, 0.04), (rx, rh - 0.04, bd - 0.04), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((rx - 0.006, 0.22, 0.04), (rx - 0.006, 0.22, bd - 0.04), (rx - 0.006, rh - 0.04, bd - 0.04), (rx - 0.006, rh - 0.04, 0.04), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    return m


def build_beaux_arts_limestone_base() -> MeshBuilder:
    m = MeshBuilder("beaux_arts_limestone_base")
    W, H = 4.80, 5.40
    m.add_box(-W / 2, 0.0, -0.45, -1.30, 0.72, 0.14, "concrete_dark")
    m.add_box(1.30, 0.0, -0.45, W / 2, 0.72, 0.14, "concrete_dark")
    m.add_box(-W / 2, 0.72, -0.45, -1.30, 4.65, 0.10, "limestone")
    m.add_box(1.30, 0.72, -0.45, W / 2, 4.65, 0.10, "limestone")
    for sx in (-1.85, 1.85):
        m.add_box(sx - 0.45, 0.72, 0.10, sx + 0.45, 4.45, 0.22, "limestone")
        m.add_box(sx - 0.52, 4.45, 0.10, sx + 0.52, 4.65, 0.30, "limestone")
    m.add_box(-W / 2, 4.65, -0.45, W / 2, 5.15, 0.22, "limestone")
    m.add_box(-W / 2 - 0.05, 5.15, -0.45, W / 2 + 0.05, H, 0.42, "limestone")

    arch_r, spring_y = 1.30, 3.20
    m.add_box(-1.30, 0.0, -0.45, 1.30, 0.55, -0.18, "concrete_dark")
    m.add_quad((-1.30, 0.55, -0.22), (1.30, 0.55, -0.22), (1.30, spring_y + arch_r, -0.22), (-1.30, spring_y + arch_r, -0.22), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)), ao=0.78)
    m.add_box(-1.30, 0.55, -0.45, 1.30, 4.65, -0.32, "concrete_dark", ao=0.50)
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
    m.add_box(-0.18, 4.32, 0.10, 0.18, 4.74, 0.26, "limestone")
    m.add_box(1.80, 3.45, 0.22, 1.90, 3.68, 0.34, "dot_bronze_steel")
    m.add_box(1.82, 3.50, 0.32, 1.88, 3.64, 0.36, "led_emissive")
    return m


def build_industrial_loading_bay() -> MeshBuilder:
    m = MeshBuilder("industrial_loading_bay")
    W, H = 5.00, 4.40
    m.add_box(-W / 2, 0.0, -0.40, -1.65, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(1.65, 0.0, -0.40, W / 2, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-1.65, 3.40, -0.40, 1.65, H, 0.0, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2, H, -0.42, W / 2, H + 0.14, 0.06, "concrete")
    m.add_box(-1.82, 3.35, -0.40, 1.82, 3.60, 0.08, "concrete")
    m.add_box(-1.65, 0.0, -0.26, 1.65, 3.35, -0.16, "corrugated_steel", uv_scale=0.80)
    for sx in (-1.85, 1.85):
        m.add_prism(sx, 0.28, 0.0, 1.05, 0.095, 0.095, 10, "safety_orange", smooth=True)
        m.add_box(sx - 0.08, 0.80, 0.0, sx + 0.08, 1.45, 0.14, "window_frame")
    m.add_box(-0.22, 3.72, 0.0, 0.22, 3.92, 0.28, "wrought_iron")
    m.add_box(-0.18, 3.69, 0.04, 0.18, 3.73, 0.24, "led_emissive")
    return m


def build_nyc_park_stone_retaining_wall() -> MeshBuilder:
    m = MeshBuilder("nyc_park_stone_retaining_wall")
    W = 4.20
    m.add_box(-W / 2, 0.0, -0.30, W / 2, 0.92, 0.30, "fieldstone", uv_scale=0.55)
    m.add_box(-W / 2, 0.92, -0.34, W / 2, 1.04, 0.34, "limestone")
    for px in (-W / 2 + 0.36, W / 2 - 0.36):
        m.add_box(px - 0.36, 0.0, -0.38, px + 0.36, 1.68, 0.38, "fieldstone", uv_scale=0.55)
        m.add_box(px - 0.42, 1.68, -0.44, px + 0.42, 1.82, 0.44, "limestone")
    fx0, fx1 = -W / 2 + 0.72, W / 2 - 0.72
    for ry in (1.16, 1.72):
        m.add_box(fx0, ry - 0.02, -0.022, fx1, ry + 0.02, 0.022, "wrought_iron")
    for i in range(1, 16):
        x = fx0 + (fx1 - fx0) * (i / 16.0)
        m.add_box(x - 0.011, 1.04, -0.011, x + 0.011, 1.80, 0.011, "wrought_iron")
        m.add_prism(x, 0.0, 1.80, 1.88, 0.018, 0.002, 4, "wrought_iron", rot_offset=math.pi / 4)
    return m


# ---------------------------------------------------------------------------
# 5 Hybrid Architectural Shells with Native GTA V Prop Sockets
# ---------------------------------------------------------------------------

def build_corner_gas_station_canopy() -> MeshBuilder:
    """
    QA FIX 5: GTA V-grade weathered NYC gas station architectural shell + corner brick
    attendant booth + empty Native GTA V prop sockets (prop_gas_pump_1a..1d, prop_bin_05a,
    prop_bollard_02a, prop_sign_gas_01) — zero blocky scripted pumps!
    """
    m = MeshBuilder("corner_gas_station_canopy")

    # 1. Corner Brick NYC Gas Station Attendant Booth / Mini-Mart (back-left, z = -3.8 -> -1.8)
    bx0, bx1, bz0, bz1, bh = -3.60, 1.20, -3.90, -1.85, 3.35
    m.add_box(bx0, 0.0, bz0, bx1, bh, bz1, "brick_nycha", uv_scale=0.58)
    m.add_box(bx0 - 0.08, bh, bz0 - 0.08, bx1 + 0.08, bh + 0.24, bz1 + 0.08, "concrete_dark")
    m.add_box(bx0 - 0.06, bh + 0.04, bz1 + 0.05, bx1 + 0.06, bh + 0.20, bz1 + 0.10, "gas_trim_yellow")
    # Bulletproof cashier pass-through window + security bars + steel side entry door
    m.add_box(-2.90, 0.95, bz1 - 0.02, -0.80, 2.35, bz1 + 0.05, "window_frame")
    m.add_quad((-2.82, 1.02, bz1 + 0.055), (-0.88, 1.02, bz1 + 0.055), (-0.88, 2.28, bz1 + 0.055), (-2.82, 2.28, bz1 + 0.055), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    for gx in (-2.42, -2.02, -1.62, -1.22):
        m.add_box(gx - 0.012, 1.02, bz1 + 0.06, gx + 0.012, 2.28, bz1 + 0.08, "wrought_iron")
    m.add_box(-0.35, 0.02, bz1 - 0.02, 0.58, 2.22, bz1 + 0.06, "dot_bronze_steel")
    m.add_box(-0.28, 1.25, bz1 + 0.062, 0.51, 2.12, bz1 + 0.072, "window_glass")

    # 2. Rounded-End Concrete Pump Island + Steel Curb Edging (centered at z = 0.85)
    iz = 0.85
    m.add_box(-2.65, 0.0, iz - 0.68, 2.65, 0.16, iz + 0.68, "concrete_dark")
    m.add_prism(-2.65, iz, 0.0, 0.16, 0.68, 0.68, 14, "concrete_dark", smooth=True)
    m.add_prism(2.65, iz, 0.0, 0.16, 0.68, 0.68, 14, "concrete_dark", smooth=True)
    m.add_box(-2.65, 0.16, iz - 0.62, 2.65, 0.18, iz + 0.62, "concrete")

    # 3. Twin Weathered Steel I-Beam Canopy Columns + Bolted Base Plates
    clear_h = 4.45
    for cx in (-1.85, 1.85):
        m.add_box(cx - 0.26, 0.16, iz - 0.26, cx + 0.26, 0.22, iz + 0.26, "wrought_iron")
        m.add_box(cx - 0.16, 0.22, iz - 0.16, cx + 0.16, clear_h, iz - 0.10, "galvanized_steel")
        m.add_box(cx - 0.16, 0.22, iz + 0.10, cx + 0.16, clear_h, iz + 0.16, "galvanized_steel")
        m.add_box(cx - 0.04, 0.22, iz - 0.10, cx + 0.04, clear_h, iz + 0.10, "galvanized_steel")

    # 4. Weathered Corrugated NYC Canopy Fascia + Recessed Soffit Ceiling + Printed RON OIL Signage
    W, D = 7.40, 4.60
    # Recessed dark concrete/metal ceiling deck + structural crossbeams + recessed fluorescent bays
    m.add_box(-W / 2 + 0.12, clear_h + 0.08, iz - D / 2 + 0.12, W / 2 - 0.12, clear_h + 0.92, iz + D / 2 - 0.12, "concrete_dark", ao=0.72)
    for bx in (-2.40, -0.80, 0.80, 2.40):
        m.add_box(bx - 0.06, clear_h, iz - D / 2 + 0.14, bx + 0.06, clear_h + 0.10, iz + D / 2 - 0.14, "el_steel")
    for lx in (-1.60, 0.0, 1.60):
        for lz in (iz - 1.15, iz + 1.15):
            m.add_box(lx - 0.45, clear_h + 0.02, lz - 0.18, lx + 0.45, clear_h + 0.09, lz + 0.18, "window_frame")
            m.add_box(lx - 0.40, clear_h + 0.01, lz - 0.12, lx + 0.40, clear_h + 0.03, lz + 0.12, "led_emissive")

    # Perimeter corrugated dark green metal fascia + yellow trim band + printed front/back brand signs
    t_fas = 0.14
    m.add_box(-W / 2, clear_h - 0.06, iz + D / 2 - t_fas, W / 2, clear_h + 0.98, iz + D / 2, "gas_green")
    m.add_box(-W / 2, clear_h - 0.06, iz - D / 2, W / 2, clear_h + 0.98, iz - D / 2 + t_fas, "gas_green")
    m.add_box(-W / 2, clear_h - 0.06, iz - D / 2, -W / 2 + t_fas, clear_h + 0.98, iz + D / 2, "gas_green")
    m.add_box(W / 2 - t_fas, clear_h - 0.06, iz - D / 2, W / 2, clear_h + 0.98, iz + D / 2, "gas_green")
    # Yellow lower fascia accent strip around all 4 sides
    m.add_box(-W / 2 - 0.01, clear_h - 0.06, iz - D / 2 - 0.01, W / 2 + 0.01, clear_h + 0.08, iz + D / 2 + 0.01, "gas_trim_yellow")
    # Printed RON OIL fascia boards on front (+Z) and rear (-Z)
    m.add_quad((-W / 2 + 0.25, clear_h + 0.08, iz + D / 2 + 0.008), (W / 2 - 0.25, clear_h + 0.08, iz + D / 2 + 0.008), (W / 2 - 0.25, clear_h + 0.92, iz + D / 2 + 0.008), (-W / 2 + 0.25, clear_h + 0.92, iz + D / 2 + 0.008), "gas_fascia_sign", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((W / 2 - 0.25, clear_h + 0.08, iz - D / 2 - 0.008), (-W / 2 + 0.25, clear_h + 0.08, iz - D / 2 - 0.008), (-W / 2 + 0.25, clear_h + 0.92, iz - D / 2 - 0.008), (W / 2 - 0.25, clear_h + 0.92, iz - D / 2 - 0.008), "gas_fascia_sign", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))

    # 5. Native GTA V Prop Sockets (placed automatically by .ymap compiler)
    m.add_socket("prop_gas_pump_1a", (-0.85, 0.18, iz), 0.0, (0.85, 2.15, 0.65), "Native GTA V fuel dispenser #1 (reskin .ytd to RON/Globe Oil)")
    m.add_socket("prop_gas_pump_1b", (0.85, 0.18, iz), 0.0, (0.85, 2.15, 0.65), "Native GTA V fuel dispenser #2")
    m.add_socket("prop_bin_05a", (0.0, 0.18, iz), 0.0, (0.55, 0.95, 0.55), "Native GTA V island trash bin / squeegee stand")
    m.add_socket("prop_bollard_02a", (-3.15, 0.0, iz - 0.45), 0.0, (0.28, 1.05, 0.28), "Native GTA V steel crash bollard NW")
    m.add_socket("prop_bollard_02a", (-3.15, 0.0, iz + 0.45), 0.0, (0.28, 1.05, 0.28), "Native GTA V steel crash bollard SW")
    m.add_socket("prop_bollard_02a", (3.15, 0.0, iz - 0.45), 0.0, (0.28, 1.05, 0.28), "Native GTA V steel crash bollard NE")
    m.add_socket("prop_bollard_02a", (3.15, 0.0, iz + 0.45), 0.0, (0.28, 1.05, 0.28), "Native GTA V steel crash bollard SE")
    m.add_socket("prop_sign_gas_01", (3.95, 0.0, iz + 1.45), 0.0, (0.90, 3.80, 0.45), "Native GTA V corner fuel price pylon")
    return m


def build_nyc_highway_gantry_barrier() -> MeshBuilder:
    m = MeshBuilder("nyc_highway_gantry_barrier")
    W, gh = 7.20, 5.45
    for sx in (-W / 2 + 0.18, W / 2 - 0.18):
        m.add_prism(sx, 0.0, 0.0, 0.48, 0.34, 0.30, 8, "concrete_dark")
        m.add_prism(sx, 0.0, 0.48, gh + 1.05, 0.18, 0.16, 10, "galvanized_steel", smooth=True)
    for ty in (gh, gh + 0.95):
        for tz in (-0.28, 0.28):
            m.add_strut((-W / 2 + 0.18, ty, tz), (W / 2 - 0.18, ty, tz), 0.055, 8, "galvanized_steel")
    for i in range(8):
        x0 = -W / 2 + 0.30 + i * ((W - 0.60) / 8.0)
        x1 = x0 + (W - 0.60) / 8.0
        m.add_strut((x0, gh, 0.28), (x1, gh + 0.95, 0.28), 0.032, 6, "galvanized_steel")
        m.add_strut((x0, gh, -0.28), (x1, gh + 0.95, -0.28), 0.032, 6, "galvanized_steel")

    for (sx0, sx1), smat in (((-2.65, -0.15), "gantry_sign_left"), ((0.20, 2.65), "gantry_sign_right")):
        m.add_box(sx0, gh - 0.35, 0.30, sx1, gh + 1.25, 0.36, "highway_green")
        m.add_quad((sx0, gh - 0.35, 0.365), (sx1, gh - 0.35, 0.365), (sx1, gh + 1.25, 0.365), (sx0, gh + 1.25, 0.365), smat, uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
        m.add_quad((sx1, gh - 0.35, 0.295), (sx0, gh - 0.35, 0.295), (sx0, gh + 1.25, 0.295), (sx1, gh + 1.25, 0.295), smat, uvs=((0, 1), (1, 1), (1, 0), (0, 0)))

    # Native GTA V concrete Jersey barrier & W-beam guardrail sockets
    m.add_socket("prop_barrier_conc_01a", (-3.15, 0.0, 0.0), 90.0, (0.65, 0.95, 3.20), "Native GTA V concrete Jersey median barrier")
    m.add_socket("prop_fnclink_02gate1", (3.05, 0.0, 0.0), 90.0, (0.35, 0.85, 3.20), "Native GTA V galvanized highway guardrail")
    return m


def build_rooftop_hvac_bulkhead() -> MeshBuilder:
    m = MeshBuilder("rooftop_hvac_bulkhead")
    m.add_box(-2.10, 0.0, -1.55, 0.65, 3.05, 1.35, "brick_nycha", uv_scale=0.58)
    m.add_box(-2.18, 3.05, -1.62, 0.72, 3.22, 1.42, "concrete")
    m.add_box(-1.18, 0.0, 1.33, -0.24, 2.12, 1.40, "window_frame")
    m.add_box(-1.12, 0.04, 1.35, -0.30, 2.06, 1.42, "dot_bronze_steel")
    m.add_box(-0.78, 2.24, 1.35, -0.64, 2.38, 1.46, "led_emissive")
    for vx, vz in ((-1.60, -0.95), (-0.30, -0.95)):
        m.add_prism(vx, vz, 3.22, 3.88, 0.07, 0.07, 10, "wrought_iron", smooth=True)

    # Native GTA V rooftop HVAC chiller & exhaust vent sockets
    m.add_socket("prop_aircon_m_01", (1.55, 0.0, -0.15), 0.0, (1.50, 1.45, 1.85), "Native GTA V commercial rooftop HVAC unit")
    m.add_socket("prop_roofvent_01a", (1.45, 0.0, 1.25), 0.0, (0.75, 0.90, 0.75), "Native GTA V rooftop exhaust turbine/vent")
    return m


def build_nycha_campus_sign() -> MeshBuilder:
    m = MeshBuilder("nycha_campus_sign")
    m.add_box(-1.28, 0.0, -0.32, 1.28, 0.52, 0.32, "brick_nycha", uv_scale=0.58)
    m.add_box(-1.34, 0.52, -0.36, 1.34, 0.62, 0.36, "concrete")
    for sx in (-0.98, 0.98):
        m.add_box(sx - 0.045, 0.62, -0.045, sx + 0.045, 2.02, 0.045, "wrought_iron")
    m.add_box(-1.04, 1.06, -0.07, 1.04, 1.96, 0.07, "wrought_iron")
    m.add_box(-0.98, 1.12, -0.08, 0.98, 1.90, 0.08, "bus_blue")
    m.add_box(-0.92, 1.66, -0.085, 0.92, 1.84, 0.085, "backboard_white")
    m.add_box(-0.88, 1.22, -0.085, 0.88, 1.56, 0.085, "backboard_white")

    # Native GTA V sidewalk bollard sockets
    m.add_socket("prop_bollard_02a", (-1.78, 0.0, 0.0), 0.0, (0.26, 0.98, 0.26), "Native GTA V campus security bollard L")
    m.add_socket("prop_bollard_02a", (1.78, 0.0, 0.0), 0.0, (0.26, 0.98, 0.26), "Native GTA V campus security bollard R")
    return m


def build_nyc_subway_entrance() -> MeshBuilder:
    m = MeshBuilder("nyc_subway_entrance")
    W, L = 2.30, 4.60
    curb_h, rail_h = 0.18, 1.12
    m.add_box(-W / 2, 0.0, -L / 2, -W / 2 + 0.18, curb_h, L / 2, "concrete")
    m.add_box(W / 2 - 0.18, 0.0, -L / 2, W / 2, curb_h, L / 2, "concrete")
    m.add_box(-W / 2, 0.0, -L / 2, W / 2, curb_h, -L / 2 + 0.18, "concrete")
    for s in range(7):
        z0 = L / 2 - 0.45 - s * 0.46
        z1 = z0 - 0.46
        y_step = max(0.02, 0.14 - s * 0.02)
        m.add_box(-W / 2 + 0.18, 0.0, z1, W / 2 - 0.18, y_step, z0, "concrete_dark", ao=0.65)
        m.add_box(-W / 2 + 0.18, y_step, z0 - 0.04, W / 2 - 0.18, y_step + 0.015, z0, "signal_yellow")
    m.add_box(-W / 2 + 0.20, 0.0, L / 2 - 0.42, W / 2 - 0.20, 0.03, L / 2, "signal_yellow")

    m.add_box(-W / 2 - 0.02, 0.0, -0.35, -W / 2 + 0.20, 2.55, 0.25, "window_frame")
    m.add_box(-W / 2 + 0.01, 2.28, -0.33, -W / 2 + 0.17, 2.48, 0.23, "sign_green")

    for side in (-1, 1):
        rx = side * (W / 2 - 0.09)
        m.add_box(rx - 0.045, rail_h - 0.05, -L / 2 + 0.06, rx + 0.045, rail_h, L / 2 - 0.06, "subway_green")
        m.add_box(rx - 0.035, curb_h + 0.08, -L / 2 + 0.06, rx + 0.035, curb_h + 0.13, L / 2 - 0.06, "subway_green")
        m.add_box(rx - 0.035, rail_h - 0.22, -L / 2 + 0.06, rx + 0.035, rail_h - 0.18, L / 2 - 0.06, "subway_green")
        for i in range(20):
            bz = -L / 2 + 0.18 + i * ((L - 0.36) / 19.0)
            m.add_box(rx - 0.014, curb_h + 0.10, bz - 0.014, rx + 0.014, rail_h - 0.04, bz + 0.014, "subway_green")
        for pz in (-L / 2 + 0.09, L / 2 - 0.09):
            m.add_box(rx - 0.08, curb_h, pz - 0.08, rx + 0.08, rail_h + 0.12, pz + 0.08, "subway_green")
        ix = side * (W / 2 - 0.22)
        m.add_strut((ix, 0.90, L / 2 - 0.10), (ix, 0.45, -L / 2 + 0.50), 0.022, 8, "aluminum")

    bz = -L / 2 + 0.09
    m.add_box(-W / 2 + 0.09, rail_h - 0.05, bz - 0.045, W / 2 - 0.09, rail_h, bz + 0.045, "subway_green")
    m.add_box(-W / 2 + 0.09, curb_h + 0.08, bz - 0.035, W / 2 - 0.09, curb_h + 0.13, bz + 0.035, "subway_green")
    for i in range(9):
        bx = -W / 2 + 0.22 + i * ((W - 0.44) / 8.0)
        m.add_box(bx - 0.014, curb_h + 0.10, bz - 0.014, bx + 0.014, rail_h - 0.04, bz + 0.014, "subway_green")

    for gx, gz in ((-W / 2 + 0.09, L / 2 - 0.09), (W / 2 - 0.09, -L / 2 + 0.09)):
        m.add_prism(gx, gz, rail_h, 3.05, 0.095, 0.068, 8, "subway_green")
        m.add_prism(gx, gz, 3.05, 3.16, 0.115, 0.09, 10, "subway_green")
        m.add_prism(gx, gz, 3.16, 3.31, 0.10, 0.19, 12, "led_emissive", smooth=True)
        m.add_prism(gx, gz, 3.31, 3.46, 0.19, 0.11, 12, "globe_green", smooth=True)
        m.add_prism(gx, gz, 3.46, 3.54, 0.11, 0.02, 12, "subway_green")

    m.add_socket("prop_bin_01a", (1.65, 0.0, L / 2 - 0.40), 0.0, (0.55, 0.95, 0.55), "Native GTA V corner litter bin by subway stairs")
    return m


ARCH_KIT_BUILDERS_21 = [
    # 16 Pure Architectural Kits (QA Fixed)
    ("brownstone_stoop", "Brownstone Stoop", "arch", "Harlem / Sugar Hill / Bed-Stuy", build_brownstone_stoop),
    ("curved_bay_window", "Curved Bow-Front Bay", "arch", "Sugar Hill / Historic Rowhouses", build_curved_bay_window),
    ("nycha_recessed_window", "NYCHA Recessed Window", "arch", "NYCHA & Brick Walk-Ups", build_nycha_recessed_window),
    ("wrought_iron_fence", "Wrought-Iron Fence", "arch", "NYCHA & Brownstone Perimeters", build_wrought_iron_fence),
    ("bodega_storefront", "Corner Bodega Storefront", "arch", "125th / Fordham / Flatbush / Fulton", build_bodega_storefront),
    ("nycha_entry_canopy", "NYCHA Lobby Canopy", "arch", "NYCHA Residential Entries", build_nycha_entry_canopy),
    ("cornice_parapet_trim", "Cornice & Parapet Trim", "arch", "Rowhouse & Tenement Rooflines", build_cornice_parapet_trim),
    ("nyc_sidewalk_shed", "Sidewalk Scaffolding Shed", "arch", "Fordham / 125th / Flatbush / Midtown", build_nyc_sidewalk_shed),
    ("elevated_subway_bent", "Elevated Subway Viaduct", "arch", "Bronx / Brooklyn / Queens El Lines", build_elevated_subway_bent),
    ("canarsie_brick_porch", "Canarsie Brick Porch", "arch", "Canarsie / South Jamaica 2-Story", build_canarsie_brick_porch),
    ("detached_gable_house_front", "Detached Gable House Front", "arch", "Canarsie / Queens / Staten Island", build_detached_gable_house_front),
    ("canarsie_arched_brick_gate", "Canarsie Brick & Arch Gate", "arch", "Canarsie / East Flatbush Lots", build_canarsie_arched_brick_gate),
    ("modern_infill_balcony_bay", "Modern Glass Balcony Bay", "arch", "Bed-Stuy / Harlem / Flushing Infill", build_modern_infill_balcony_bay),
    ("beaux_arts_limestone_base", "Beaux-Arts Limestone Base", "arch", "FiDi / Lower Manhattan / Civic", build_beaux_arts_limestone_base),
    ("industrial_loading_bay", "Warehouse Loading Bay", "arch", "Queensbridge / DUMBO Industrial", build_industrial_loading_bay),
    ("nyc_park_stone_retaining_wall", "Park Stone Retaining Wall", "arch", "Sugar Hill / St. George / Parks", build_nyc_park_stone_retaining_wall),

    # 5 Hybrid Architectural Shells with Native GTA V Prop Sockets
    ("corner_gas_station_canopy", "NYC Gas Station + Booth", "hybrid", "Corner Lot + Native GTA V Pumps", build_corner_gas_station_canopy),
    ("nyc_highway_gantry_barrier", "Highway Truss Gantry", "hybrid", "Expressway + Native Barriers", build_nyc_highway_gantry_barrier),
    ("rooftop_hvac_bulkhead", "Rooftop Stair Bulkhead", "hybrid", "Roof Access + Native HVAC Sockets", build_rooftop_hvac_bulkhead),
    ("nycha_campus_sign", "NYCHA Campus Sign Plinth", "hybrid", "Campus Entry + Native Bollards", build_nycha_campus_sign),
    ("nyc_subway_entrance", "NYC Subway Stair Enclosure", "hybrid", "Sidewalk Transit + Native Bin Socket", build_nyc_subway_entrance),
]


# ---------------------------------------------------------------------------
# Three.js r187 QA Viewer: Tab 1 (21 Kits + Sockets) & Tab 2 (1-Block NYC Corner)
# ---------------------------------------------------------------------------

INSPECT_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NYC Arch Kit v2 + 1-Block NYC Corner Intersection QA</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #141820; color: #eef2f7; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; overflow: hidden; }
  #hud {
    position: fixed; top: 12px; left: 12px; right: 12px; z-index: 10;
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    background: rgba(15, 19, 26, 0.88); backdrop-filter: blur(10px);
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
  button.tab-corner.active { background: #059669; border-color: #34d399; }
  #labels { position: fixed; inset: 0; pointer-events: none; z-index: 5; }
  .tag {
    position: absolute; transform: translate(-50%, -100%);
    background: rgba(12, 15, 22, 0.86); border: 1px solid rgba(255,255,255,0.16);
    border-radius: 6px; padding: 4px 8px; text-align: center; white-space: nowrap;
  }
  .tag strong { display: block; font-size: 11px; color: #f8fafc; }
  .tag span { font-size: 10px; color: #94a3b8; }
  .socket-tag {
    position: absolute; transform: translate(-50%, -100%);
    background: rgba(6, 32, 46, 0.90); border: 1px solid rgba(56, 189, 248, 0.55);
    border-radius: 5px; padding: 2px 6px; font-size: 10px; color: #7dd3fc; white-space: nowrap;
  }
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
    <div class="title">NYC Architectural Kit v2 — Photogrammetry PBR + Native GTA V Prop Sockets</div>
    <div class="sub" id="status">Loading sky HDRI, 21 PBR modules &amp; 1-block NYC corner intersection...</div>
  </div>
  <div class="controls">
    <button id="btnTabGrid" class="active">Tab 1: 21 Kits Grid</button>
    <button id="btnTabCorner" class="tab-corner">Tab 2: 1-Block NYC Corner Scene</button>
    <select id="selAsset"><option value="">Inspect Single Piece...</option></select>
    <select id="selLight">
      <option value="day">NYC Daylight (HDRI)</option>
      <option value="golden">Golden Hour</option>
      <option value="night">Night Street</option>
    </select>
    <button id="btnSockets" class="active">GTA V Sockets</button>
    <button id="btnEyeLevel">1.75m Player Eye-Level</button>
    <button id="btnLabels" class="active">Labels</button>
  </div>
</div>
<div id="labels"></div>

<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RGBELoader } from 'three/addons/loaders/RGBELoader.js';

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(42, innerWidth / innerHeight, 0.08, 320);
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(innerWidth, innerHeight);
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.00;
document.body.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.06;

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

const hemi = new THREE.HemisphereLight(0xdbeafe, 0x5c5349, 0.85);
scene.add(hemi);
const bounceFill = new THREE.DirectionalLight(0xcbdcf5, 0.72);
bounceFill.position.set(-22, 16, -16);
scene.add(bounceFill);

const sun = new THREE.DirectionalLight(0xfff4e2, 2.45);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.camera.near = 1;
sun.shadow.camera.far = 130;
const d = 52;
sun.shadow.camera.left = -d; sun.shadow.camera.right = d;
sun.shadow.camera.top = d; sun.shadow.camera.bottom = -d;
sun.shadow.bias = -0.0004;
scene.add(sun);

const texLoader = new THREE.TextureLoader();
const asphDiff = texLoader.load('./asphalt_diff.jpg');
const asphNor = texLoader.load('./asphalt_nor.jpg');
const asphArm = texLoader.load('./asphalt_arm.jpg');
asphDiff.colorSpace = THREE.SRGBColorSpace;
for (const t of [asphDiff, asphNor, asphArm]) {
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(42, 42);
}

const gridRoot = new THREE.Group();
const cornerRoot = new THREE.Group();
cornerRoot.visible = false;
scene.add(gridRoot, cornerRoot);

const gridFloor = new THREE.Mesh(
  new THREE.PlaneGeometry(180, 180),
  new THREE.MeshStandardMaterial({
    map: asphDiff, normalMap: asphNor, roughnessMap: asphArm, aoMap: asphArm,
    roughness: 0.92, metalness: 0.04, normalScale: new THREE.Vector2(1.1, 1.1)
  })
);
gridFloor.rotation.x = -Math.PI / 2;
gridFloor.receiveShadow = true;
gridRoot.add(gridFloor);

// 1.75m Player Reference Capsule
const humanRef = new THREE.Group();
const hMat = new THREE.MeshStandardMaterial({ color: 0x38bdf8, roughness: 0.5, transparent: true, opacity: 0.82 });
const torso = new THREE.Mesh(new THREE.CapsuleGeometry(0.22, 0.92, 6, 12), hMat);
torso.position.y = 0.90;
const head = new THREE.Mesh(new THREE.SphereGeometry(0.13, 12, 10), hMat);
head.position.y = 1.62;
humanRef.add(torso, head);
humanRef.position.set(-12.0, 0, 8.0);
gridRoot.add(humanRef);

function applyLighting(mode) {
  if (mode === 'day') {
    if (skyEnv) { scene.background = skyEnv; scene.environment = skyEnv; }
    scene.fog = new THREE.Fog(0xaec6df, 60, 160);
    sun.color.setHex(0xfff4e2);
    sun.intensity = 2.45;
    sun.position.set(20, 30, 24);
    hemi.intensity = 0.85;
    scene.environmentIntensity = 0.95;
    renderer.toneMappingExposure = 1.00;
  } else if (mode === 'golden') {
    scene.background = new THREE.Color(0x5a474c);
    scene.fog = new THREE.Fog(0x5a474c, 48, 130);
    sun.color.setHex(0xffae62);
    sun.intensity = 3.1;
    sun.position.set(30, 10, 18);
    hemi.intensity = 0.65;
    scene.environmentIntensity = 0.55;
    renderer.toneMappingExposure = 1.05;
  } else {
    scene.background = new THREE.Color(0x090d16);
    scene.fog = new THREE.Fog(0x090d16, 42, 115);
    sun.color.setHex(0x6b8ec4);
    sun.intensity = 0.55;
    sun.position.set(-14, 22, 18);
    hemi.intensity = 0.45;
    scene.environmentIntensity = 0.22;
    renderer.toneMappingExposure = 1.18;
  }
}
applyLighting('day');

const loader = new GLTFLoader();
const manifest = await (await fetch('./kit_manifest.json?v=' + Date.now())).json();
const templates = {};
const entries = [];
const socketVisuals = [];
const labelsEl = document.getElementById('labels');
const selAsset = document.getElementById('selAsset');
const btnTabGrid = document.getElementById('btnTabGrid');
const btnTabCorner = document.getElementById('btnTabCorner');
const btnSockets = document.getElementById('btnSockets');
const btnEyeLevel = document.getElementById('btnEyeLevel');
const btnLabels = document.getElementById('btnLabels');
const statusEl = document.getElementById('status');

let activeTab = 'grid';
let showSockets = true;
let showLabels = true;
let eyeLevel = false;

function buildSocketHelper(sock, parentGroup) {
  const [bw, bh, bd] = sock.bbox_m;
  const geom = new THREE.BoxGeometry(bw, bh, bd);
  const edges = new THREE.EdgesGeometry(geom);
  const isPump = sock.archetype.includes('pump');
  const colHex = isPump ? 0x38bdf8 : 0xfbbf24;
  const line = new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: colHex }));
  const fill = new THREE.Mesh(
    geom,
    new THREE.MeshBasicMaterial({ color: colHex, transparent: true, opacity: 0.14, depthWrite: false })
  );
  const holder = new THREE.Group();
  holder.position.set(sock.local_pos[0], sock.local_pos[1] + bh * 0.5, sock.local_pos[2]);
  holder.rotation.y = THREE.MathUtils.degToRad(sock.rot_z_deg || 0);
  holder.add(line, fill);
  parentGroup.add(holder);

  const stag = document.createElement('div');
  stag.className = 'socket-tag';
  stag.textContent = sock.archetype;
  labelsEl.appendChild(stag);
  socketVisuals.push({ holder, stag, topY: sock.local_pos[1] + bh + 0.08 });
}

// Load all 21 .glb models into Tab 1 Grid & cache templates for Tab 2 Corner Scene
const cols = 6, spacingX = 8.4, spacingZ = 8.8;
const totalRows = Math.ceil(manifest.assets.length / cols);

for (let i = 0; i < manifest.assets.length; i++) {
  const meta = manifest.assets[i];
  const col = i % cols;
  const row = Math.floor(i / cols);
  const gx = (col - (cols - 1) / 2) * spacingX;
  const gz = (row - (totalRows - 1) / 2) * spacingZ;

  const group = new THREE.Group();
  group.position.set(gx, 0, gz);

  const plinth = new THREE.Mesh(
    new THREE.BoxGeometry(5.8, 0.08, 5.8),
    new THREE.MeshStandardMaterial({ color: 0x4e5156, roughness: 0.92, metalness: 0.04 })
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
  templates[meta.id] = model;

  const sockHolder = new THREE.Group();
  sockHolder.position.y = 0.08;
  for (const s of (meta.native_sockets || [])) {
    buildSocketHelper(s, sockHolder);
  }
  group.add(sockHolder);
  gridRoot.add(group);

  const tag = document.createElement('div');
  tag.className = 'tag';
  const sockBadge = meta.native_sockets?.length ? ` • ${meta.native_sockets.length} GTA V sockets` : '';
  tag.innerHTML = `<strong>${meta.label}</strong><span>${meta.triangles} tris${sockBadge}</span>`;
  labelsEl.appendChild(tag);

  const opt = document.createElement('option');
  opt.value = meta.id;
  opt.textContent = `${meta.label} (${meta.triangles} tris)`;
  selAsset.appendChild(opt);

  entries.push({ meta, group, model, tag });
}

// ---------------------------------------------------------------------------
// Tab 2: Build 1-Block NYC Corner Intersection Scene (Harlem / Bronx)
// ---------------------------------------------------------------------------
function buildCornerScene() {
  // 1. Crowned Scanned Asphalt Roadway Base (76m x 76m)
  const roadAsphDiff = asphDiff.clone();
  roadAsphDiff.needsUpdate = true;
  roadAsphDiff.repeat.set(22, 22);
  const roadAsphNor = asphNor.clone();
  roadAsphNor.needsUpdate = true;
  roadAsphNor.repeat.set(22, 22);
  const roadAsphArm = asphArm.clone();
  roadAsphArm.needsUpdate = true;
  roadAsphArm.repeat.set(22, 22);

  const roadMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(76, 76),
    new THREE.MeshStandardMaterial({
      map: roadAsphDiff, normalMap: roadAsphNor, roughnessMap: roadAsphArm, aoMap: roadAsphArm,
      color: 0x8f9399, roughness: 0.88, metalness: 0.05, normalScale: new THREE.Vector2(1.25, 1.25)
    })
  );
  roadMesh.rotation.x = -Math.PI / 2;
  roadMesh.receiveShadow = true;
  cornerRoot.add(roadMesh);

  // Road Markings: Double-Yellow Centerlines, White Lane Dashes, Zebra Crosswalks & Red BUS ONLY Lane
  const yellowMat = new THREE.MeshStandardMaterial({ color: 0xd99b1e, roughness: 0.78 });
  const whiteMat = new THREE.MeshStandardMaterial({ color: 0xd8dce0, roughness: 0.78 });
  const busRedMat = new THREE.MeshStandardMaterial({ color: 0x7c1d1d, roughness: 0.84 });

  // Double yellow lines along N-S Avenue (x = 0) and E-W Cross Street (z = 0)
  for (const offset of [-0.14, 0.14]) {
    for (const segZ of [-24.5, 24.5]) {
      const l = new THREE.Mesh(new THREE.PlaneGeometry(0.11, 25), yellowMat);
      l.rotation.x = -Math.PI / 2;
      l.position.set(offset, 0.008, segZ);
      cornerRoot.add(l);
    }
    for (const segX of [-24.5, 24.5]) {
      const l = new THREE.Mesh(new THREE.PlaneGeometry(25, 0.11), yellowMat);
      l.rotation.x = -Math.PI / 2;
      l.position.set(segX, 0.008, offset);
      cornerRoot.add(l);
    }
  }

  // Red MTA "BUS ONLY" curb lane along east side of Avenue (x = +5.4)
  for (const segZ of [-24.5, 24.5]) {
    const busLane = new THREE.Mesh(new THREE.PlaneGeometry(3.1, 25), busRedMat);
    busLane.rotation.x = -Math.PI / 2;
    busLane.position.set(5.45, 0.006, segZ);
    cornerRoot.add(busLane);
  }

  // White dashed lane dividers
  for (const lx of [-3.6, 3.6]) {
    for (let z = -34; z <= 34; z += 4.5) {
      if (Math.abs(z) < 11.5) continue;
      const dMesh = new THREE.Mesh(new THREE.PlaneGeometry(0.12, 2.2), whiteMat);
      dMesh.rotation.x = -Math.PI / 2;
      dMesh.position.set(lx, 0.008, z);
      cornerRoot.add(dMesh);
    }
  }

  // High-visibility NYC Zebra Crosswalks on all 4 legs of the intersection
  for (let i = -5; i <= 5; i++) {
    for (const cz of [-9.4, 9.4]) {
      const bar = new THREE.Mesh(new THREE.PlaneGeometry(0.55, 2.8), whiteMat);
      bar.rotation.x = -Math.PI / 2;
      bar.position.set(i * 1.15, 0.009, cz);
      cornerRoot.add(bar);
    }
    for (const cx of [-9.4, 9.4]) {
      const bar = new THREE.Mesh(new THREE.PlaneGeometry(2.8, 0.55), whiteMat);
      bar.rotation.x = -Math.PI / 2;
      bar.position.set(cx, 0.009, i * 1.15);
      cornerRoot.add(bar);
    }
  }

  // 2. Four 15cm Raised Concrete Sidewalk Quadrants + Beveled Granite Curbs
  const swMat = new THREE.MeshStandardMaterial({ color: 0x8c8a84, roughness: 0.92, metalness: 0.03 });
  const curbMat = new THREE.MeshStandardMaterial({ color: 0x6b6a66, roughness: 0.88, metalness: 0.06 });
  const quadrants = [
    [-22.5, -22.5], // NW: Harlem Commercial + Brownstone Block
    [22.5, -22.5],  // NE: NYC Gas Station + Booth Corner Lot
    [-22.5, 22.5],  // SW: NYCHA Brick Campus Block
    [22.5, 22.5],   // SE: Modern Infill + Canarsie Porch Block
  ];
  for (const [qx, qz] of quadrants) {
    const sw = new THREE.Mesh(new THREE.BoxGeometry(30.0, 0.15, 30.0), swMat);
    sw.position.set(qx, 0.075, qz);
    sw.receiveShadow = true;
    cornerRoot.add(sw);

    const curb = new THREE.Mesh(new THREE.BoxGeometry(30.24, 0.16, 30.24), curbMat);
    curb.position.set(qx, 0.07, qz);
    curb.receiveShadow = true;
    cornerRoot.add(curb);
  }

  function placeKit(id, x, y, z, rotDeg = 0, withSockets = false) {
    const tpl = templates[id];
    if (!tpl) return;
    const clone = tpl.clone();
    clone.position.set(x, y, z);
    clone.rotation.y = THREE.MathUtils.degToRad(rotDeg);
    cornerRoot.add(clone);

    if (withSockets) {
      const meta = manifest.assets.find(a => a.id === id);
      const wrap = new THREE.Group();
      wrap.position.set(x, y, z);
      wrap.rotation.y = THREE.MathUtils.degToRad(rotDeg);
      for (const s of (meta?.native_sockets || [])) {
        buildSocketHelper(s, wrap);
      }
      cornerRoot.add(wrap);
    }
  }

  // NW Quadrant (x <= -7.5, z <= -7.5): Corner Bodega + Brownstone Stoop + Curved Bay + Sidewalk Shed
  const brickWallMat = new THREE.MeshStandardMaterial({ color: 0x693429, roughness: 0.94 });
  const brownWallMat = new THREE.MeshStandardMaterial({ color: 0x5c3b2e, roughness: 0.94 });
  const nwCornerCore = new THREE.Mesh(new THREE.BoxGeometry(11.0, 11.2, 11.0), brickWallMat);
  nwCornerCore.position.set(-16.2, 5.6 + 0.15, -16.2);
  nwCornerCore.castShadow = true;
  nwCornerCore.receiveShadow = true;
  cornerRoot.add(nwCornerCore);

  placeKit('bodega_storefront', -13.0, 0.15, -10.65, 0);
  placeKit('bodega_storefront', -17.4, 0.15, -10.65, 0);
  placeKit('nyc_sidewalk_shed', -17.4, 0.15, -9.25, 0);
  placeKit('cornice_parapet_trim', -13.0, 11.35, -10.65, 0);
  placeKit('cornice_parapet_trim', -17.4, 11.35, -10.65, 0);
  placeKit('nyc_subway_entrance', -9.2, 0.15, -14.8, 90, true);

  // Adjacent Brownstone Townhouse Row along West Avenue
  const brownRow = new THREE.Mesh(new THREE.BoxGeometry(9.5, 10.4, 11.0), brownWallMat);
  brownRow.position.set(-16.8, 5.2 + 0.15, -27.2);
  brownRow.castShadow = true;
  cornerRoot.add(brownRow);
  placeKit('brownstone_stoop', -12.0, 0.15, -24.5, 90);
  placeKit('curved_bay_window', -12.0, 0.15, -29.2, 90);
  placeKit('curved_bay_window', -12.0, 3.45, -29.2, 90);
  placeKit('curved_bay_window', -12.0, 6.75, -29.2, 90);
  placeKit('wrought_iron_fence', -9.6, 0.15, -29.2, 90);

  // NE Quadrant (x >= 7.5, z <= -7.5): Weathered NYC Gas Station + Booth + Native Pump Sockets
  placeKit('corner_gas_station_canopy', 15.8, 0.15, -14.2, -35, true);

  // SW Quadrant (x <= -7.5, z >= 7.5): NYCHA Brick Slab + Entry Canopy + Campus Sign + Fence
  const nychaSlab = new THREE.Mesh(new THREE.BoxGeometry(14.0, 16.5, 12.0), brickWallMat);
  nychaSlab.position.set(-18.5, 8.25 + 0.15, 18.0);
  nychaSlab.castShadow = true;
  cornerRoot.add(nychaSlab);
  placeKit('nycha_entry_canopy', -11.4, 0.15, 16.5, 90);
  placeKit('nycha_recessed_window', -11.45, 4.2, 14.0, 90);
  placeKit('nycha_recessed_window', -11.45, 4.2, 19.0, 90);
  placeKit('nycha_recessed_window', -11.45, 7.6, 14.0, 90);
  placeKit('nycha_recessed_window', -11.45, 7.6, 19.0, 90);
  placeKit('wrought_iron_fence', -9.4, 0.15, 12.5, 90);
  placeKit('wrought_iron_fence', -9.4, 0.15, 20.5, 90);
  placeKit('nycha_campus_sign', -9.2, 0.15, 9.8, 135, true);
  placeKit('rooftop_hvac_bulkhead', -17.5, 16.65, 17.5, 0, true);

  // SE Quadrant (x >= 7.5, z >= 7.5): Modern Glass Balcony Infill + Canarsie Brick Porch
  const modernCore = new THREE.Mesh(
    new THREE.BoxGeometry(10.0, 9.8, 10.0),
    new THREE.MeshStandardMaterial({ color: 0x20242b, roughness: 0.65 })
  );
  modernCore.position.set(16.8, 4.9 + 0.15, 16.0);
  modernCore.castShadow = true;
  cornerRoot.add(modernCore);
  placeKit('modern_infill_balcony_bay', 11.75, 0.15, 15.5, -90);
  placeKit('modern_infill_balcony_bay', 11.75, 3.35, 15.5, -90);
  placeKit('modern_infill_balcony_bay', 11.75, 6.55, 15.5, -90);
  placeKit('canarsie_brick_porch', 15.5, 0.15, 10.9, 180);
  placeKit('canarsie_arched_brick_gate', 20.4, 0.15, 9.8, 180);
}
buildCornerScene();

function setGridCamera() {
  camera.position.set(0, 23.0, 39.0);
  controls.target.set(0, 2.0, 0);
  controls.update();
}

function setCornerCamera() {
  if (eyeLevel) {
    // 1.75m player eye-level standing on NW sidewalk corner looking across the intersection
    camera.position.set(-8.6, 1.90, -8.6);
    controls.target.set(8.0, 2.4, -4.0);
  } else {
    camera.position.set(24.0, 16.5, 26.0);
    controls.target.set(-2.0, 2.5, -2.0);
  }
  controls.update();
}

function switchTab(tab) {
  activeTab = tab;
  gridRoot.visible = (tab === 'grid');
  cornerRoot.visible = (tab === 'corner');
  btnTabGrid.classList.toggle('active', tab === 'grid');
  btnTabCorner.classList.toggle('active', tab === 'corner');

  if (tab === 'grid') {
    selAsset.value = '';
    entries.forEach(e => { e.group.visible = true; });
    setGridCamera();
  } else {
    setCornerCamera();
  }
}

function focusEntry(entry) {
  switchTab('grid');
  btnTabGrid.classList.remove('active');
  entries.forEach(e => { e.group.visible = (e === entry); });
  const box = new THREE.Box3().setFromObject(entry.model);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const dist = Math.max(size.x, size.y, size.z, 1.4) * 1.75;
  camera.position.set(center.x + dist * 0.65, center.y + dist * 0.28, center.z + dist * 0.90);
  controls.target.copy(center);
  controls.update();
}

const totalTris = manifest.assets.reduce((s, a) => s + a.triangles, 0);
const totalSockets = manifest.assets.reduce((s, a) => s + (a.native_sockets?.length || 0), 0);
statusEl.textContent = `${entries.length} Architectural & Hybrid PBR modules (${totalTris.toLocaleString()} tris) • ${totalSockets} Native GTA V Prop Sockets`;
setGridCamera();

btnTabGrid.onclick = () => switchTab('grid');
btnTabCorner.onclick = () => switchTab('corner');
document.getElementById('selLight').onchange = e => applyLighting(e.target.value);
selAsset.onchange = () => {
  if (!selAsset.value) return switchTab('grid');
  const found = entries.find(e => e.meta.id === selAsset.value);
  if (found) focusEntry(found);
};
btnSockets.onclick = () => {
  showSockets = !showSockets;
  btnSockets.classList.toggle('active', showSockets);
  socketVisuals.forEach(sv => { sv.holder.visible = showSockets; });
};
btnEyeLevel.onclick = () => {
  eyeLevel = !eyeLevel;
  btnEyeLevel.classList.toggle('active', eyeLevel);
  if (activeTab !== 'corner') switchTab('corner');
  else setCornerCamera();
};
btnLabels.onclick = () => {
  showLabels = !showLabels;
  btnLabels.classList.toggle('active', showLabels);
};

window.addEventListener('resize', () => {
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

const proj = new THREE.Vector3();
const worldPos = new THREE.Vector3();
function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);

  for (const e of entries) {
    const visible = activeTab === 'grid' && e.group.visible && showLabels;
    if (!visible) { e.tag.style.display = 'none'; continue; }
    e.tag.style.display = 'block';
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

  for (const sv of socketVisuals) {
    let parentVis = true;
    sv.holder.traverseAncestors(a => { if (!a.visible) parentVis = false; });
    const vis = showSockets && showLabels && parentVis;
    if (!vis) { sv.stag.style.display = 'none'; continue; }
    sv.stag.style.display = 'block';
    sv.holder.getWorldPosition(worldPos);
    worldPos.y += 0.55;
    worldPos.project(camera);
    if (worldPos.z > 1) {
      sv.stag.style.opacity = '0';
    } else {
      sv.stag.style.opacity = '1';
      sv.stag.style.left = `${(worldPos.x * 0.5 + 0.5) * innerWidth}px`;
      sv.stag.style.top = `${(-worldPos.y * 0.5 + 0.5) * innerHeight}px`;
    }
  }
}
animate();
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Build NYC Architectural Kit v2 + Native GTA V Prop Sockets + 1-Block Corner Scene")
    parser.add_argument("--out", default="assets/kit_of_parts", help="Output directory")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Shared CC0 PBR texture cache")
    parser.add_argument("--res", default="1k", choices=["1k", "2k"], help="Poly Haven texture resolution")
    parser.add_argument("--serve", action="store_true", help="Launch local HTTP server & open 3D QA viewer")
    parser.add_argument("--port", type=int, default=8960, help="Local preview server port")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    cache_dir = Path(args.tex_cache).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ph_tex, hdr_path = ensure_polyhaven_assets(cache_dir, res=args.res)
    mat_catalog = build_material_catalog(ph_tex, cache_dir)

    if hdr_path and hdr_path.exists():
        shutil.copy2(hdr_path, out_dir / "studio_sky.hdr")
    asph_dir = cache_dir / "asphalt_07"
    shutil.copy2(asph_dir / f"diff_{args.res}.jpg", out_dir / "asphalt_diff.jpg")
    shutil.copy2(asph_dir / f"nor_gl_{args.res}.jpg", out_dir / "asphalt_nor.jpg")
    shutil.copy2(asph_dir / f"arm_{args.res}.jpg", out_dir / "asphalt_arm.jpg")

    manifest_assets = []
    all_sockets_index = {}

    print(f"Building NYC Architectural Kit v2 ({len(ARCH_KIT_BUILDERS_21)} PBR modules) -> {out_dir}\n")
    print(f"{'ASSET ID':<30} {'TYPE':<7} {'TRIS':>6}  {'SOCKETS':>7}  USE CASE")
    print("-" * 96)

    for asset_id, label, kind, usage, builder_fn in ARCH_KIT_BUILDERS_21:
        mesh = builder_fn()
        glb_name = f"{asset_id}.glb"
        glb_path = out_dir / glb_name
        mesh.export_glb(glb_path, mat_catalog)
        bmin, bmax = mesh.bounds()
        dims = [round(bmax[0] - bmin[0], 2), round(bmax[1] - bmin[1], 2), round(bmax[2] - bmin[2], 2)]
        tris = mesh.tri_count()
        sock_count = len(mesh.sockets)
        print(f"{asset_id:<30} {kind:<7} {tris:>6}  {sock_count:>7}  {usage}")

        if mesh.sockets:
            all_sockets_index[asset_id] = mesh.sockets

        manifest_assets.append({
            "id": asset_id,
            "label": label,
            "kind": kind,
            "file": glb_name,
            "usage": usage,
            "triangles": tris,
            "dimensions_m": dims,
            "bounds_min": [round(v, 3) for v in bmin],
            "bounds_max": [round(v, 3) for v in bmax],
            "native_sockets": mesh.sockets,
        })

    manifest = {
        "schema_version": 7,
        "coordinate_system": "glTF_Y_UP_METERS",
        "pbr_source": "PolyHaven_CC0_Photogrammetry",
        "asset_count": len(manifest_assets),
        "assets": manifest_assets,
    }
    (out_dir / "kit_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "native_prop_sockets.json").write_text(json.dumps(all_sockets_index, indent=2), encoding="utf-8")
    (out_dir / "inspect_kit.html").write_text(INSPECT_HTML, encoding="utf-8")

    total_tris = sum(a["triangles"] for a in manifest_assets)
    total_socks = sum(len(v) for v in all_sockets_index.values())
    print("-" * 96)
    print(f"Done: {len(manifest_assets)} .glb modules ({total_tris:,} tris) + {total_socks} native GTA V prop sockets.\n")

    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
        url = f"http://127.0.0.1:{args.port}/inspect_kit.html"
        print(f"Opening NYC Arch Kit v2 + 1-Block Corner QA studio at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped local preview server.")


if __name__ == "__main__":
    main()
