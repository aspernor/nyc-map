"""Dark GTA V pause-map renderer for the Project ROME Option A v6 world atlas.

Three 4096 x 4096 PNGs:

* ``01_nyc_real_gis_gta_map.png``: real NYC / NJ geography (UTM 18N) with the 49
  street-snapped zones overlaid.
* ``02_project_rome_liberty_gta_map_clean.png``: Pure GTA V Dark Pause Map for
  the Option A v6 100%-playable 1:1 Liberty City layout (wall-to-wall carved 1:1
  local streets, real LION expressways, inland coastal rings, 15 shoreline-to-
  shoreline crossings, olive-charcoal parks, crisp neighborhood labels, NO
  colored zone overlays).
* ``03_project_rome_liberty_gta_map_zones.png``: Same Option A v6 base with the
  49 Tier-A zone outlines, subtle Tier-B Voronoi seam lines, numbered badges,
  1 km coordinate grid, dashed +-4,000 m bounds, and full legend.

The Option A 2x-supersampled base image is rendered **once** and cloned for the
zones overlay pass, and ``paint_zones`` batches masks by the 6 group colors
(6 masks instead of 98) for ~10x faster overlay rendering.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
import shapely
import shapely.ops
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from src.gis import world_atlas as wa
from src.gis import world_atlas_compress as wc

Image.MAX_IMAGE_PIXELS = None

OCEAN = (0x3A, 0x4B, 0x57)
SURF = (0x5E, 0x78, 0x86)
SURF_INNER = (0x7E, 0x98, 0xA4)
LAND = (0x1B, 0x1D, 0x1F)
PARK = (0x2E, 0x42, 0x30)
LOCAL_TIER_B = (0x96, 0x9B, 0xA0)
LOCAL = (0xAC, 0xB1, 0xB6)
ARTERIAL = (0xCF, 0xD3, 0xD7)
SEAM_LINE = (0x66, 0x72, 0x7B)
RAIL = (0x55, 0x5C, 0x63)
WHITE = (0xF4, 0xF4, 0xF2)
CASING_CORE = (0x23, 0x26, 0x29)
TUNNEL = (0x9A, 0xA0, 0xA6)
FERRY = (0xB8, 0xCC, 0xD6)
GRID = (0xFF, 0xFF, 0xFF)

GROUP_COLORS = {
    "bronx": (0xE8, 0x52, 0x3C),
    "manhattan": (0x3E, 0xA6, 0xE8),
    "brooklyn": (0xB4, 0x63, 0xE0),
    "queens": (0x3D, 0xC4, 0x74),
    "hubs": (0xF6, 0xBA, 0x3A),
    "safe_zones": (0x8F, 0xE3, 0xDB),
}
GROUP_LEGEND = [
    ("bronx", "Bronx turfs (7)"),
    ("manhattan", "Manhattan turfs (6)"),
    ("brooklyn", "Brooklyn turfs (8)"),
    ("queens", "Queens turfs (7)"),
    ("hubs", "Commercial & civic hubs (6)"),
    ("safe_zones", "Civilian safe zones (4)"),
]

POI_STYLE = {
    "hospital":   {"bg": (0xD9, 0x38, 0x3A), "fg": (255, 255, 255), "glyph": "+", "r": 14, "label": "Hospital (4)"},
    "police":     {"bg": (0x2B, 0x74, 0xDA), "fg": (255, 255, 255), "glyph": "P", "r": 14, "label": "Police Precinct / HQ (5)"},
    "prison":     {"bg": (0xE0, 0x7A, 0x22), "fg": (255, 255, 255), "glyph": "R", "r": 14, "label": "Rikers Prison (1)"},
    "industrial": {"bg": (0xC9, 0x97, 0x2E), "fg": (18, 20, 22),    "glyph": "I", "r": 13, "label": "Port / Trucking Hub (3)"},
    "helipad":    {"bg": (0x24, 0x29, 0x2E), "fg": (245, 248, 250), "glyph": "H", "r": 12, "label": "Helipad (3)"},
    "subway":     {"bg": (0x27, 0xB8, 0xCC), "fg": (14, 18, 22),    "glyph": "M", "r": 11, "label": "Subway Station (10)"},
}
REGION_LABELS = [
    ("THE BRONX", 40.846, -73.866),
    ("MANHATTAN", 40.776, -73.972),
    ("BROOKLYN", 40.640, -73.944),
    ("QUEENS", 40.712, -73.815),
    ("STATEN ISLAND", 40.585, -74.150),
    ("NEW JERSEY", 40.748, -74.085),
]
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\bahnschrift.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            f = ImageFont.truetype(path, size)
            try:
                f.set_variation_by_name(weight)
            except Exception:
                pass
            return f
        except OSError:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# canvas
# ---------------------------------------------------------------------------

class Canvas:
    def __init__(self, bounds: tuple[float, float, float, float], size: int = 4096, ss: int = 2, bg=OCEAN):
        self.minx, self.miny, self.maxx, self.maxy = bounds
        self.size = size
        self.ss = ss
        self.W = size * ss
        self.kx = self.W / (self.maxx - self.minx)
        self.ky = self.W / (self.maxy - self.miny)
        self.img = Image.new("RGB", (self.W, self.W), bg)

    def clone(self) -> "Canvas":
        c = Canvas((self.minx, self.miny, self.maxx, self.maxy), size=self.size, ss=self.ss)
        c.img = self.img.copy()
        return c

    def px(self, c: np.ndarray) -> list[tuple[float, float]]:
        c = np.asarray(c)
        x = (c[:, 0] - self.minx) * self.kx
        y = (self.maxy - c[:, 1]) * self.ky
        return list(zip(x.tolist(), y.tolist()))

    def fpx(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.minx) * self.kx / self.ss, (self.maxy - y) * self.ky / self.ss)

    def mask(self) -> Image.Image:
        return Image.new("L", (self.W, self.W), 0)

    def polys(self, m: Image.Image, geom: Any, fill: int = 255) -> None:
        d = ImageDraw.Draw(m)
        parts = [g for g in _iter_polys(geom)]
        parts.sort(key=lambda p: -p.area)
        for p in parts:
            ext = self.px(np.asarray(p.exterior.coords))
            if len(ext) >= 3:
                d.polygon(ext, fill=fill)
            for h in p.interiors:
                hc = self.px(np.asarray(h.coords))
                if len(hc) >= 3:
                    d.polygon(hc, fill=0)

    def lines(self, m: Image.Image, geoms: Iterable[Any], width: int, fill: int = 255) -> None:
        d = ImageDraw.Draw(m)
        for g in geoms:
            for ln in _iter_lines(g):
                c = self.px(np.asarray(ln.coords))
                if len(c) >= 2:
                    d.line(c, fill=fill, width=width, joint="curve")

    def paint(self, color: tuple[int, int, int], m: Image.Image, opacity: float = 1.0) -> None:
        if opacity < 1.0:
            m = m.point(lambda v, o=opacity: int(v * o))
        self.img.paste(color, (0, 0), m)

    def finish(self) -> Image.Image:
        return self.img.resize((self.size, self.size), Image.LANCZOS)


def _iter_polys(g: Any):
    if g is None or g.is_empty:
        return
    if isinstance(g, Polygon):
        yield g
    elif isinstance(g, MultiPolygon):
        yield from g.geoms
    elif hasattr(g, "geoms"):
        for x in g.geoms:
            yield from _iter_polys(x)


def _iter_lines(g: Any):
    if g is None or g.is_empty:
        return
    if isinstance(g, LineString):
        yield g
    elif isinstance(g, MultiLineString):
        yield from g.geoms
    elif isinstance(g, Polygon):
        yield g.exterior
    elif hasattr(g, "geoms"):
        for x in g.geoms:
            yield from _iter_lines(x)


def _dash(lines: Iterable[Any], on: float, off: float) -> list[LineString]:
    out = []
    for g in lines:
        for ln in _iter_lines(g):
            L = ln.length
            t = 0.0
            while t < L:
                seg = shapely.ops.substring(ln, t, min(t + on, L))
                if seg.length > 0:
                    out.append(seg)
                t += on + off
    return out


def paint_water_land(cv: Canvas, land: Any, *, halo_px: float = 9.0) -> None:
    """Ocean already filled; add feathered surf halo then charcoal land."""
    m = cv.mask()
    cv.polys(m, land)
    q = 4
    small = m.resize((max(1, cv.W // q), max(1, cv.W // q)), Image.BOX)
    wide = small.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(max(1.0, halo_px * cv.ss / q)))
    near = small.filter(ImageFilter.GaussianBlur(max(1.0, halo_px * 0.30 * cv.ss / q)))
    cv.paint(SURF, wide.resize((cv.W, cv.W), Image.BILINEAR), 0.85)
    cv.paint(SURF_INNER, near.resize((cv.W, cv.W), Image.BILINEAR), 0.55)
    cv.paint(LAND, m)


def paint_parks(cv: Canvas, parks: list[Any]) -> None:
    if not parks:
        return
    m = cv.mask()
    for p in parks:
        cv.polys(m, p)
    cv.paint(PARK, m)


def paint_roads(cv: Canvas, by_class: dict[str, list[Any]], *, scale: float = 1.0) -> None:
    s = cv.ss * scale

    def w(px: float) -> int:
        return max(1, int(round(px * s)))

    if by_class.get("rail"):
        m = cv.mask(); cv.lines(m, by_class["rail"], w(0.9)); cv.paint(RAIL, m)
    if by_class.get("tier_b_local"):
        m = cv.mask(); cv.lines(m, by_class["tier_b_local"], w(1.0)); cv.paint(LOCAL_TIER_B, m, 0.86)
    if by_class.get("tier_a_local"):
        m = cv.mask(); cv.lines(m, by_class["tier_a_local"], w(1.1)); cv.paint(LOCAL, m, 0.96)
    elif by_class.get("local"):
        m = cv.mask(); cv.lines(m, by_class["local"], w(1.0)); cv.paint(LOCAL, m, 0.90)
    art = (by_class.get("arterial") or []) + (by_class.get("seam_arterial") or [])
    if art:
        m = cv.mask(); cv.lines(m, art, w(1.65)); cv.paint(ARTERIAL, m)
    if by_class.get("tunnel"):
        m = cv.mask(); cv.lines(m, _dash(by_class["tunnel"], 90.0 / cv.kx * cv.ss, 60.0 / cv.kx * cv.ss), w(1.8)); cv.paint(TUNNEL, m)
    if by_class.get("ramp"):
        m = cv.mask(); cv.lines(m, by_class["ramp"], w(1.4)); cv.paint(WHITE, m, 0.92)
    big = (by_class.get("expressway") or []) + (by_class.get("bridge") or [])
    if big:
        outer = cv.mask(); cv.lines(outer, by_class.get("expressway") or [], w(4.2)); cv.lines(outer, by_class.get("bridge") or [], w(5.2))
        inner = cv.mask(); cv.lines(inner, by_class.get("expressway") or [], w(1.8)); cv.lines(inner, by_class.get("bridge") or [], w(2.2))
        cv.paint(WHITE, outer)
        cv.paint(CASING_CORE, inner)


def paint_zones(cv: Canvas, zones: list[tuple[dict[str, Any], Any]], *, outline_px: float, fill_opacity: float = 0.34) -> None:
    """Batch fills and outlines by group color (6 masks instead of 98)."""
    by_grp: dict[str, list[Any]] = {}
    for z, poly in zones:
        by_grp.setdefault(z["group"], []).append(poly)
    if fill_opacity > 0.0:
        for grp, plist in by_grp.items():
            m = cv.mask()
            for poly in plist:
                cv.polys(m, poly)
            cv.paint(GROUP_COLORS[grp], m, fill_opacity)
    if outline_px > 0.0:
        ow = max(2, int(round(outline_px * cv.ss)))
        for grp, plist in by_grp.items():
            m = cv.mask()
            cv.lines(m, [p.boundary for p in plist], ow)
            cv.paint(GROUP_COLORS[grp], m)


# ---------------------------------------------------------------------------
# labels & chrome
# ---------------------------------------------------------------------------

@dataclass
class Placed:
    box: tuple[float, float, float, float]


def _overlaps(b: tuple[float, float, float, float], others: list[tuple[float, float, float, float]]) -> bool:
    x0, y0, x1, y1 = b
    for o in others:
        if x0 < o[2] and x1 > o[0] and y0 < o[3] and y1 > o[1]:
            return True
    return False


def draw_text(d: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, f: ImageFont.FreeTypeFont, fill=(255, 255, 255),
              stroke: int = 3, stroke_fill=(10, 11, 12), anchor: str = "lm") -> None:
    d.text(xy, text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill, anchor=anchor)


def place_zone_labels(img: Image.Image, items: list[dict[str, Any]], *, badge_r: int, f_num: ImageFont.FreeTypeFont,
                      f_lbl: ImageFont.FreeTypeFont, rings: list[float], reserved: list[tuple[float, float, float, float]] | None = None,
                      inside_first: bool = False, draw_badges: bool = True, text_stroke: int = 3) -> None:
    d = ImageDraw.Draw(img)
    taken: list[tuple[float, float, float, float]] = list(reserved or [])
    if draw_badges:
        for it in items:
            x, y = it["anchor"]
            taken.append((x - badge_r - 1, y - badge_r - 1, x + badge_r + 1, y + badge_r + 1))
    W = img.width
    for it in sorted(items, key=lambda t: (t["anchor"][1], t["anchor"][0])):
        x, y = it["anchor"]
        tw = d.textlength(it["label"], font=f_lbl)
        th = getattr(f_lbl, "size", 16) * 1.05
        chosen = None
        cands: list[tuple[float, float, str]] = []
        if inside_first:
            dy_in = (badge_r + 4) if draw_badges else (-th / 2)
            cands.append((x - tw / 2, y + dy_in, "inside"))
        for r in rings:
            for k in range(16):
                a = -math.pi / 2 + k * math.pi / 8
                cx, cy = x + r * math.cos(a), y + r * math.sin(a)
                if math.cos(a) < -0.2:
                    lx = cx - tw
                elif math.cos(a) > 0.2:
                    lx = cx
                else:
                    lx = cx - tw / 2
                cands.append((lx, cy - th / 2, "ring"))
        own = (x - badge_r - 1, y - badge_r - 1, x + badge_r + 1, y + badge_r + 1)
        for lx, ly, kind in cands:
            b = (lx - 3, ly - 2, lx + tw + 3, ly + th + 2)
            if b[0] < 8 or b[1] < 8 or b[2] > W - 8 or b[3] > W - 8:
                continue
            others = [t for t in taken if t != own] if draw_badges else taken
            if not _overlaps(b, others):
                chosen = (lx, ly, kind, b)
                break
        if chosen is None:
            lx, ly = x + (badge_r + 4 if draw_badges else -tw / 2), y - th / 2
            chosen = (lx, ly, "fallback", (lx, ly, lx + tw, ly + th))
        lx, ly, kind, b = chosen
        taken.append(b)
        if draw_badges and kind != "inside":
            tx = min(max(x, b[0]), b[2])
            ty = min(max(y, b[1]), b[3])
            if math.hypot(tx - x, ty - y) > badge_r + 3:
                d.line([(x, y), (tx, ty)], fill=(10, 11, 12), width=4)
                d.line([(x, y), (tx, ty)], fill=it["color"], width=2)
        lbl_col = (248, 248, 246) if draw_badges else (244, 246, 248)
        draw_text(d, (lx, ly + th / 2), it["label"], f_lbl, fill=lbl_col, stroke=text_stroke, anchor="lm")
    if draw_badges:
        for it in items:
            x, y = it["anchor"]
            d.ellipse((x - badge_r, y - badge_r, x + badge_r, y + badge_r), fill=it["color"], outline=(10, 11, 12), width=2)
            d.text((x, y + 0.5), str(it["n"]), font=f_num, fill=(12, 12, 12), anchor="mm")


def draw_legend(img: Image.Image, *, x: int, y: int, title: str, subtitle_lines: list[str],
                scale_bar: tuple[float, float, str] | None, width: int = 640,
                ferry_key: bool = False, include_groups: bool = True, seam_key: bool = False) -> tuple[int, int, int, int]:
    d = ImageDraw.Draw(img, "RGBA")
    f_t = font(42)
    f_s = font(20, "Regular")
    f_l = font(21, "SemiBold")
    rows = (len(GROUP_LEGEND) if include_groups else 0) + 5 + (1 if ferry_key else 0) + (1 if seam_key else 0)
    h = 70 + 30 * len(subtitle_lines) + 34 * rows + (70 if scale_bar else 0) + 20
    d.rounded_rectangle((x, y, x + width, y + h), radius=14, fill=(14, 15, 17, 224), outline=(90, 96, 102, 255), width=2)
    cy = y + 18
    d.text((x + 22, cy), title, font=f_t, fill=(246, 246, 244, 255))
    cy += 56
    for s in subtitle_lines:
        d.text((x + 22, cy), s, font=f_s, fill=(178, 184, 190, 255))
        cy += 30
    cy += 8
    if include_groups:
        for g, lbl in GROUP_LEGEND:
            c = GROUP_COLORS[g]
            d.rectangle((x + 24, cy + 4, x + 58, cy + 24), fill=c + (150,), outline=c + (255,), width=3)
            d.text((x + 72, cy + 2), lbl, font=f_l, fill=(236, 236, 234, 255))
            cy += 34

    def key_line(label: str, draw_fn) -> None:
        nonlocal cy
        draw_fn(cy + 14)
        d.text((x + 72, cy + 2), label, font=f_l, fill=(236, 236, 234, 255))
        cy += 34

    key_line("Expressway / bridge (double-cased)", lambda yy: (d.line((x + 24, yy, x + 58, yy), fill=WHITE + (255,), width=9),
                                                            d.line((x + 24, yy, x + 58, yy), fill=CASING_CORE + (255,), width=3)))
    key_line("Arterial / Tier-B seam avenue", lambda yy: d.line((x + 24, yy, x + 58, yy), fill=ARTERIAL + (255,), width=3))
    key_line("1:1 LION / NJOGIS local street", lambda yy: d.line((x + 24, yy, x + 58, yy), fill=LOCAL + (255,), width=2))
    key_line("Tunnel (submerged)", lambda yy: [d.line((x + 24 + k * 12, yy, x + 31 + k * 12, yy), fill=TUNNEL + (255,), width=3) for k in range(3)])
    key_line("Rail (LION)", lambda yy: d.line((x + 24, yy, x + 58, yy), fill=(120, 128, 136, 255), width=2))
    if ferry_key:
        key_line("Staten Island Ferry", lambda yy: [d.line((x + 24 + k * 12, yy, x + 31 + k * 12, yy), fill=FERRY + (255,), width=3) for k in range(3)])
    if seam_key:
        key_line("Tier-B territory seam", lambda yy: d.line((x + 24, yy, x + 58, yy), fill=SEAM_LINE + (255,), width=2))
    if scale_bar:
        px_len, _metres, lbl = scale_bar
        cy += 12
        bx = x + 24
        seg = px_len / 4
        for i in range(4):
            col = (240, 240, 238, 255) if i % 2 == 0 else (60, 64, 68, 255)
            d.rectangle((bx + i * seg, cy, bx + (i + 1) * seg, cy + 12), fill=col, outline=(240, 240, 238, 255))
        d.text((bx, cy + 18), "0", font=f_s, fill=(200, 204, 208, 255))
        d.text((bx + px_len, cy + 18), lbl, font=f_s, fill=(200, 204, 208, 255), anchor="ma")
        cy += 50
    return (x, y, x + width, y + h)


def draw_north(img: Image.Image, x: int, y: int) -> tuple[int, int, int, int]:
    d = ImageDraw.Draw(img)
    d.polygon([(x, y - 34), (x - 16, y + 14), (x, y + 4), (x + 16, y + 14)], fill=(244, 244, 242), outline=(10, 11, 12))
    draw_text(d, (x, y - 52), "N", font(30), anchor="mm")
    return (x - 24, y - 72, x + 24, y + 20)


# ---------------------------------------------------------------------------
# map 01 : real GIS (unchanged)
# ---------------------------------------------------------------------------

def classify_lines(data: wa.AtlasData, idx: Iterable[int]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {c: [] for c in wa.ROAD_CLASSES}
    for i in idx:
        out[str(data.road_class[i])].append(data.road_geoms[i])
    return out


def real_frame(data: wa.AtlasData, zone_polys: dict[str, Any], margin: float = 900.0) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = unary_union([data.nyc_land] + list(zone_polys.values())).bounds
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    h = max(maxx - minx, maxy - miny) / 2 + margin
    return (cx - h, cy - h, cx + h, cy + h)


def render_real(data: wa.AtlasData, spec: dict[str, Any], zone_polys: dict[str, Any], out_path, *, size: int = 4096, log=print) -> dict[str, Any]:
    frame = real_frame(data, zone_polys)
    cv = Canvas(frame, size=size)
    fbox = box(*frame)
    land = data.land.intersection(fbox)
    paint_water_land(cv, land, halo_px=10.0)
    tree = STRtree(data.road_geoms)
    idx = tree.query(fbox)
    by = classify_lines(data, idx)
    by["rail"] = list(data.rail_geoms)
    paint_roads(cv, by, scale=0.85)
    zmeta = {z["id"]: z for z in spec["zones"]}
    paint_zones(cv, [(zmeta[k], p) for k, p in zone_polys.items()], outline_px=1.6, fill_opacity=0.55)
    img = cv.finish()
    log("  map01 geometry done")
    d = ImageDraw.Draw(img)
    for name, la, lo in REGION_LABELS:
        x, y = wa.latlon_to_utm(la, lo)
        fx, fy = cv.fpx(x, y)
        draw_text(d, (fx, fy), name, font(54), fill=(120, 128, 134), stroke=4, stroke_fill=(16, 17, 19), anchor="mm")
    res_m = (frame[2] - frame[0]) / size
    legend = draw_legend(img, x=40, y=40, title="PROJECT ROME  \u00b7  REAL GIS ATLAS",
                         subtitle_lines=["Real NYC + NJ geography, true scale (UTM 18N)",
                                         "NYC DCP Borough Boundaries + LION  \u00b7  NJOGIS roads/coast",
                                         "49 zones grown from whole LION / rail / shoreline faces",
                                         f"{size} px = {(frame[2] - frame[0]) / 1000:.1f} km  \u00b7  1 px = {res_m:.1f} m"],
                         scale_bar=(5000 / res_m, 5000, "5 km"))
    north = draw_north(img, size - 70, 110)
    items = []
    for k, p in zone_polys.items():
        z = zmeta[k]
        rp = p.representative_point() if z["type"] == "hub" else p.centroid
        ax, ay = cv.fpx(rp.x, rp.y)
        items.append({"n": z["n"], "label": z["map_label"], "color": GROUP_COLORS[z["group"]], "anchor": (ax, ay)})
    place_zone_labels(img, items, badge_r=13, f_num=font(17), f_lbl=font(19, "SemiBold"),
                      rings=[22, 34, 48, 64, 82, 104, 130, 160, 200], reserved=[legend, north])
    img.save(out_path, optimize=True)
    return {"path": str(out_path), "pixels": [size, size], "frame_utm_m": [round(v, 1) for v in frame],
            "extent_m": [round(frame[2] - frame[0], 1), round(frame[3] - frame[1], 1)], "metres_per_px": round(res_m, 3),
            "crs": wa.UTM}


# ---------------------------------------------------------------------------
# maps 02 & 03 : Option A v6 100%-playable 1:1 Liberty City pause maps
# ---------------------------------------------------------------------------

def draw_pois(img: Image.Image, cv: Canvas, pois: list[dict[str, Any]], *, show_labels: bool = False) -> list[tuple[float, float, float, float]]:
    if not pois:
        return []
    d = ImageDraw.Draw(img, "RGBA")
    f_sym = font(18, "Bold")
    f_sub = font(15, "Bold")
    f_lbl = font(15, "SemiBold")
    boxes: list[tuple[float, float, float, float]] = []
    order = {"subway": 0, "helipad": 1, "industrial": 2, "police": 3, "hospital": 4, "prison": 5}
    for p in sorted(pois, key=lambda x: order.get(x.get("kind", ""), 0)):
        st = POI_STYLE.get(p.get("kind", ""))
        if not st or "layout_xy_m" not in p:
            continue
        wx, wy = p["layout_xy_m"]
        px, py = cv.fpx(wx, wy)
        r = st["r"]
        bg = st["bg"] + (245,)
        fg = st["fg"] + (255,)
        kind = p["kind"]
        if kind == "subway":
            d.rounded_rectangle((px - r, py - r, px + r, py + r), radius=4, fill=bg, outline=(12, 14, 16, 255), width=2)
            d.text((px, py), st["glyph"], font=f_sub, fill=fg, anchor="mm")
        elif kind == "industrial":
            pts = [(px, py - r - 2), (px + r + 2, py), (px, py + r + 2), (px - r - 2, py)]
            d.polygon(pts, fill=bg, outline=(12, 14, 16, 255))
            d.text((px, py), st["glyph"], font=f_sub, fill=fg, anchor="mm")
        else:
            d.ellipse((px - r - 2, py - r - 2, px + r + 2, py + r + 2), fill=(12, 14, 16, 240))
            d.ellipse((px - r, py - r, px + r, py + r), fill=bg, outline=(245, 247, 250, 235), width=2)
            d.text((px, py), st["glyph"], font=f_sym, fill=fg, anchor="mm")
        boxes.append((px - r - 4, py - r - 4, px + r + 4, py + r + 4))
        if show_labels and kind in ("hospital", "police", "prison", "industrial"):
            draw_text(d, (px, py + r + 11), p["label"], f_lbl, fill=(235, 239, 244), stroke=3, anchor="mm")
    return boxes


def draw_poi_legend(img: Image.Image, *, x: int, y: int, width: int = 330) -> tuple[int, int, int, int]:
    d = ImageDraw.Draw(img, "RGBA")
    f_h = font(18, "Bold")
    f_t = font(17, "SemiBold")
    f_g = font(14, "Bold")
    row_h = 30
    h = 46 + len(POI_STYLE) * row_h + 10
    box_rect = (x, y, x + width, y + h)
    d.rounded_rectangle(box_rect, radius=10, fill=(14, 17, 20, 224), outline=(92, 108, 120, 180), width=2)
    d.text((x + 18, y + 14), "CITY SERVICES & POIS", font=f_h, fill=(235, 240, 244, 255))
    cy = y + 52
    for kind in ("hospital", "police", "prison", "industrial", "helipad", "subway"):
        st = POI_STYLE[kind]
        r = 10
        cx = x + 28
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=st["bg"] + (255,), outline=(240, 244, 248, 220), width=1)
        d.text((cx, cy), st["glyph"], font=f_g, fill=st["fg"] + (255,), anchor="mm")
        d.text((x + 50, cy), st["label"], font=f_t, fill=(224, 229, 234, 255), anchor="lm")
        cy += row_h
    return box_rect


def _borough_label_anchors(lay: wc.Layout, world: dict[str, Any]) -> list[tuple[str, float, float]]:
    if wc._is_nyc_utm(lay.zone_polys):
        anchors_ll = [
            ("THE BRONX",     "bronx",         40.846, -73.845),
            ("MANHATTAN",     "manhattan",     40.774, -73.968),
            ("BROOKLYN",      "bk_qn",         40.625, -73.965),
            ("QUEENS",        "bk_qn",         40.720, -73.882),
            ("STATEN ISLAND", "staten_island", 40.620, -74.115),
            ("NEW JERSEY",    "new_jersey",    40.782, -74.018),
        ]
        out: list[tuple[str, float, float]] = []
        for name, lm, lat, lon in anchors_ll:
            ux, uy = wa.latlon_to_utm(lat, lon)
            pt = wc.silhouette_warp_points(lay, np.array([[ux, uy]]), landmass=lm)[0]
            out.append((name, float(pt[0]), float(pt[1])))
        return out
    out = []
    groups = {
        "THE BRONX": [z for z in lay.zone_polys if z.startswith("bx_") or z == "hub_fordham"],
        "MANHATTAN": [z for z in lay.zone_polys if z.startswith("mn_") or z in ("hub_125th", "hub_midtown", "hub_midtown_civic")],
        "BROOKLYN": [z for z in lay.zone_polys if z.startswith("bk_") or z == "hub_fulton_atlantic"],
        "QUEENS": [z for z in lay.zone_polys if z.startswith("qn_") or z == "hub_steinway"],
        "STATEN ISLAND": [z for z in lay.zone_polys if z.startswith("si_")],
        "NEW JERSEY": [z for z in lay.zone_polys if z.startswith("nj_")],
    }
    for name, zids in groups.items():
        if not zids:
            continue
        c = unary_union([lay.zone_layout_poly(z) for z in zids]).centroid
        out.append((name, float(c.x), float(c.y)))
    return out


def _draw_grid_and_bounds(img: Image.Image, cv: Canvas, half_canvas: float, size: int) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    f_g = font(22, "SemiBold")
    max_km = int(math.floor(half_canvas / 1000.0))
    for km in range(-max_km, max_km + 1):
        v = km * 1000.0
        gx, _ = cv.fpx(v, 0)
        _, gy = cv.fpx(0, v)
        a = 65 if km else 115
        d.line((gx, 0, gx, size), fill=GRID + (a,), width=1 if km else 2)
        d.line((0, gy, size, gy), fill=GRID + (a,), width=1 if km else 2)
        lbl = f"{km:+d} km" if km else "0"
        d.text((gx + 6, size - 34), lbl, font=f_g, fill=(220, 224, 228, 225))
        d.text((10, gy - 28), lbl, font=f_g, fill=(220, 224, 228, 225))
    if half_canvas >= 4000.0:
        x0, y0 = cv.fpx(-4000, 4000)
        x1, y1 = cv.fpx(4000, -4000)
        for t in range(int(x0), int(x1), 24):
            d.line((t, y0, min(t + 12, x1), y0), fill=(255, 255, 255, 185), width=3)
            d.line((t, y1, min(t + 12, x1), y1), fill=(255, 255, 255, 185), width=3)
        for t in range(int(y0), int(y1), 24):
            d.line((x0, t, x0, min(t + 12, y1)), fill=(255, 255, 255, 185), width=3)
            d.line((x1, t, x1, min(t + 12, y1)), fill=(255, 255, 255, 185), width=3)


def render_liberty_pair(
    data: wa.AtlasData,
    spec: dict[str, Any],
    lay: wc.Layout,
    out_clean_path,
    out_zones_path,
    *,
    world: dict[str, Any],
    size: int = 4096,
    half_canvas: float | None = None,
    log=print,
) -> dict[str, Any]:
    """Render both Option A v6 GTA V Pause Maps from a single shared 2x-supersampled base."""
    ib = world["island"].bounds if not world["island"].is_empty else (-3000, -3000, 3000, 3000)
    if half_canvas is None:
        max_abs = max(abs(ib[0]), abs(ib[1]), abs(ib[2]), abs(ib[3]))
        half_canvas = 2816.0 if max_abs <= 2680.0 else (3328.0 if max_abs <= 3180.0 else 4096.0)
    frame = (-half_canvas, -half_canvas, half_canvas, half_canvas)
    cv_base = Canvas(frame, size=size)

    paint_water_land(cv_base, world["island"], halo_px=12.0)
    paint_parks(cv_base, world.get("parks") or [])
    ferry = world.get("ferry")
    if ferry is not None and not ferry.is_empty:
        m = cv_base.mask()
        cv_base.lines(m, _dash([ferry], 70.0, 50.0), max(1, int(round(1.6 * cv_base.ss))))
        cv_base.paint(FERRY, m)
    paint_roads(cv_base, world["roads"], scale=1.0)
    transit = world.get("transit")
    if transit:
        from src.gis import world_atlas_transit as wt

        wt.paint_transit(cv_base, transit)
    log("  Option A v6 shared 2x base geometry done")

    zmeta = {z["id"]: z for z in spec["zones"]}
    borough_anchors = _borough_label_anchors(lay, world)
    res_m = (2.0 * half_canvas) / size
    chk = world["checks"]

    # ------------------------------------------------------------------
    # Output A: 02_project_rome_liberty_gta_map_clean.png (Pure GTA V)
    # ------------------------------------------------------------------
    img_clean = cv_base.finish()
    dc = ImageDraw.Draw(img_clean)
    for bname, bx, by in borough_anchors:
        fx, fy = cv_base.fpx(bx, by)
        draw_text(dc, (fx, fy), bname, font(62), fill=(142, 150, 156), stroke=5, stroke_fill=(12, 13, 15), anchor="mm")
    leg_c = draw_legend(
        img_clean, x=56, y=56, width=630,
        title="PROJECT ROME  \u00b7  LIBERTY NYC",
        subtitle_lines=[
            "Option A v6: Liberty-Sized (~8.5 km\u00b2) 1:1 Seam-Carved NYC",
            f"{chk['landmasses_count']} landmasses ({chk['landmass_extent_km'][0]:.1f} x {chk['landmass_extent_km'][1]:.1f} km \u00b7 {chk['playable_land_km2']:.1f} km\u00b2)  \u00b7  fold 0.0%",
            f"100% true 1:1 LION/NJOGIS streets  \u00b7  Bayonne loop + Rikers",
            f"{size} px = {2 * half_canvas / 1000:.2f} km  \u00b7  1 px = {res_m:.2f} m",
        ],
        scale_bar=(1000.0 / res_m, 1000, "1 km"),
        ferry_key=True, include_groups=False,
    )
    poi_leg_c = draw_poi_legend(img_clean, x=56, y=leg_c[3] + 18)
    extra_c: list = []
    if transit:
        tr_leg = wt.draw_transit_legend(img_clean, x=56, y=poi_leg_c[3] + 18, transit=transit, font=font)
        extra_c = [tr_leg] + wt.draw_stops(img_clean, cv_base, transit)
    poi_boxes_c = draw_pois(img_clean, cv_base, world.get('pois') or [], show_labels=False) + extra_c
    north_c = draw_north(img_clean, size - 72, 110)
    clean_items = []
    for k in lay.zone_polys:
        z = zmeta[k]
        p = lay.zone_layout_poly(k)
        rp = p.representative_point() if z["type"] == "hub" else p.centroid
        ax, ay = cv_base.fpx(rp.x, rp.y)
        clean_items.append({"n": z["n"], "label": z["map_label"], "color": (244, 246, 248), "anchor": (ax, ay)})
    place_zone_labels(
        img_clean, clean_items, badge_r=0, f_num=font(18), f_lbl=font(23, "SemiBold"),
        rings=[24, 46, 72, 104, 140], reserved=[leg_c, poi_leg_c, north_c] + poi_boxes_c, inside_first=True,
        draw_badges=False, text_stroke=4,
    )
    img_clean.save(out_clean_path, optimize=True)
    log(f"  wrote clean GTA map -> {out_clean_path}")

    # ------------------------------------------------------------------
    # Output B: 03_project_rome_liberty_gta_map_zones.png (Zones + Seams)
    # ------------------------------------------------------------------
    cv_zones = cv_base.clone()
    if world.get("seam_lines"):
        ms = cv_zones.mask()
        cv_zones.lines(ms, _dash(world["seam_lines"], 34.0, 22.0), max(2, int(round(1.4 * cv_zones.ss))))
        cv_zones.paint(SEAM_LINE, ms, 0.85)
    zl = [(zmeta[k], lay.zone_layout_poly(k)) for k in lay.zone_polys]
    paint_zones(cv_zones, zl, outline_px=2.4, fill_opacity=0.28)
    img_zones = cv_zones.finish()
    _draw_grid_and_bounds(img_zones, cv_zones, half_canvas, size)
    dz = ImageDraw.Draw(img_zones)
    for bname, bx, by in borough_anchors:
        fx, fy = cv_zones.fpx(bx, by)
        draw_text(dz, (fx, fy), bname, font(60), fill=(130, 138, 144), stroke=4, stroke_fill=(14, 15, 17), anchor="mm")
    leg_z = draw_legend(
        img_zones, x=56, y=56, width=650,
        title="PROJECT ROME  \u00b7  LIBERTY NYC ZONES",
        subtitle_lines=[
            "Option A v6: 38 True-1:1 Zones + 26 City POIs (~250p Target)",
            f"Extent: {chk['landmass_extent_km'][0]:.1f} x {chk['landmass_extent_km'][1]:.1f} km  \u00b7  fold-over 0.0% (exact)",
            f"Connected: {chk['network']['zones_connected']}/{chk['network']['zones_total']} zones  \u00b7  1:1 filler, {chk.get('seam_km', 0)} km seam avenues",
            f"{size} px = {2 * half_canvas / 1000:.2f} km  \u00b7  1 px = {res_m:.2f} m  \u00b7  1 km grid",
        ],
        scale_bar=(1000.0 / res_m, 1000, "1 km"),
        ferry_key=True, include_groups=True, seam_key=True,
    )
    poi_leg_z = draw_poi_legend(img_zones, x=56, y=leg_z[3] + 18)
    extra_z: list = []
    if transit:
        tr_leg = wt.draw_transit_legend(img_zones, x=56, y=poi_leg_z[3] + 18, transit=transit, font=font)
        extra_z = [tr_leg] + wt.draw_stops(img_zones, cv_zones, transit)
    poi_boxes_z = draw_pois(img_zones, cv_zones, world.get('pois') or [], show_labels=False) + extra_z
    north_z = draw_north(img_zones, size - 72, 110)
    zone_items = []
    for k in lay.zone_polys:
        z = zmeta[k]
        p = lay.zone_layout_poly(k)
        rp = p.representative_point() if z["type"] == "hub" else p.centroid
        ax, ay = cv_zones.fpx(rp.x, rp.y)
        zone_items.append({"n": z["n"], "label": z["map_label"], "color": GROUP_COLORS[z["group"]], "anchor": (ax, ay)})
    place_zone_labels(
        img_zones, zone_items, badge_r=17, f_num=font(21), f_lbl=font(23, "SemiBold"),
        rings=[30, 46, 64, 86, 112, 144, 180], reserved=[leg_z, poi_leg_z, north_z] + poi_boxes_z, inside_first=True, draw_badges=True,
    )
    img_zones.save(out_zones_path, optimize=True)
    log(f"  wrote zones + seams map -> {out_zones_path}")

    meta_common = {
        "pixels": [size, size],
        "canvas_m": [-half_canvas, -half_canvas, half_canvas, half_canvas],
        "extent_m": [2 * half_canvas, 2 * half_canvas],
        "metres_per_px": round(res_m, 3),
        "playable_bounds_m": [-3200, -3200, 3200, 3200],
        "zones_bounds_m": lay.stats["zones_bounds_m"],
        "zones_extent_m": lay.stats["zones_extent_m"],
    }
    return {
        "map02_clean": {"path": str(out_clean_path), **meta_common},
        "map03_zones": {"path": str(out_zones_path), **meta_common},
    }


def render_compressed(data: wa.AtlasData, spec: dict[str, Any], lay: wc.Layout, out_path, *, world: dict[str, Any],
                      size: int = 4096, half_canvas: float | None = None, log=print) -> dict[str, Any]:
    """Backwards-compatible single-path wrapper."""
    from pathlib import Path

    p = Path(out_path)
    p_zones = p.with_name(p.stem + "_zones" + p.suffix)
    res = render_liberty_pair(data, spec, lay, p, p_zones, world=world, size=size, half_canvas=half_canvas, log=log)
    return res["map02_clean"]
