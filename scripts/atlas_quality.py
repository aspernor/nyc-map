"""Quality layer for the 6-inch atlas generator (scripts/build_all_mlo_atlases.py).

* ShadowAwareImage   – drop-in for RawRgbImage: every colour sample avoids cast shadows (or corrects
                       them with the tile's measured sun/shadow gain) and reports how it was taken.
* classify_ground_cover – per-tile paved / turf / soil / shadow ground-cover polygons from 2 m cells.
* dedupe_atlas_tiles – one canonical feature per physical object across the 4 m tile overlap.
* nearest_named_label / building_label – real names for unnamed paths and generic buildings.
* relabel_atlas_with_catalog – joins <slot>_building_colors.json (address, BIN, class, facade) back
                       into the merged atlas JSON after the colour engine has run.

Leaf-off (spring 2024) imagery: turf is told apart by texture and warm/olive chroma, not greenness.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SOURCE_M_PER_PX = 0.1524  # NYS 2024 6-inch true ortho
GROUND_CELL_M = 2.0
GROUND_MIN_AREA_M2 = 30.0
GROUND_ITEM_MIN_AREA_M2 = 40.0
GROUND_ITEMS_PER_TILE = 4
GROUND_CLASSES = ("paved", "turf", "soil", "shadow")


def native_raw_px(span_m: float, max_px: int) -> int:
    """Pixels that cover `span_m` at the source's native 6-inch GSD (never above the sheet size)."""
    return int(max(64, min(max_px, math.ceil(span_m / SOURCE_M_PER_PX))))


def _hex(rgb: Iterable[float]) -> str:
    r, g, b = (int(max(0, min(255, round(float(v))))) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _luma(a: np.ndarray) -> np.ndarray:
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


class ShadowAwareImage:
    """RGB tile reader that knows where the cast shadows are.

    Shadow mask: pixels much darker than the tile's median *and* (for the mid-dark band) blue-shifted,
    the signature of skylight-only illumination. Opened with a 3 px min/max filter so asphalt grain
    and dark roofs are not mistaken for shadow.
    """

    def __init__(self, img_path: Path, w: int, h: int):
        im = Image.open(img_path).convert("RGB")
        if im.size != (w, h):
            im = im.resize((w, h), Image.Resampling.LANCZOS)
        self.w, self.h = w, h
        self.arr = np.asarray(im, dtype=np.uint8)
        f = self.arr.astype(np.float32)
        self.luma = _luma(f)
        med = float(np.median(self.luma))
        blue_shift = (f[..., 2] - f[..., 0]) > 4.0
        # skylight-only shadow is blue-shifted; only near-black pixels qualify without the blue cast
        # (a neutral dark tar roof in a bright tile is a surface, not a shadow)
        dark = (self.luma < 0.40 * med) & (self.luma < 70.0)
        mid_dark_blue = (self.luma < 0.78 * med) & (self.luma < 112.0) & blue_shift
        raw = ((dark | mid_dark_blue).astype(np.uint8)) * 255
        m = Image.fromarray(raw, "L").filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
        self.shadow = np.asarray(m) > 127
        self.shadow_frac = float(self.shadow.mean())
        sun = f[~self.shadow]
        sh = f[self.shadow]
        if len(sun) > 100 and len(sh) > 100:
            gain = np.median(sun, axis=0) / np.maximum(1.0, np.median(sh, axis=0))
            self.shadow_gain = np.clip(gain, 1.0, 3.5)
        else:
            self.shadow_gain = np.array([1.8, 1.75, 1.6], dtype=np.float32)
        self.sample_seq = 0
        self.last_meta: dict[str, Any] = {}

    # --- compatibility with the old RawRgbImage buffer readers ---------------------------------------
    @property
    def buf(self) -> bytes:
        return self.arr.tobytes()

    def _finish(self, rgb: np.ndarray, shadow_frac: float, method: str) -> tuple[str, list[int]]:
        out = [int(max(0, min(255, round(float(v))))) for v in rgb]
        self.sample_seq += 1
        self.last_meta = {"method": method, "shadow_frac": round(float(shadow_frac), 2)}
        return _hex(out), out

    def _pick(self, px: np.ndarray, sh: np.ndarray, lo: float, hi: float, min_sunlit: float = 0.25):
        """Luma-percentile band [lo, hi) of the sunlit pixels; shadow-corrected fallback."""
        n = len(px)
        if n == 0:
            return None
        sf = float(sh.mean()) if n else 0.0
        sun = px[~sh]
        if len(sun) >= max(3, int(min_sunlit * n)):
            pool, method = sun, "sunlit"
        else:
            pool, method = np.clip(px * self.shadow_gain, 0, 255), "shadow_corrected"
        order = np.argsort(_luma(pool), kind="stable")
        a = int(len(order) * lo)
        b = max(a + 1, int(len(order) * hi))
        return pool[order[a:b]].mean(axis=0), sf, method

    def sample_patch(self, x: float, y: float, radius: int = 2, prefer_bright: bool = False):
        cx = max(0, min(self.w - 1, int(round(x))))
        cy = max(0, min(self.h - 1, int(round(y))))
        band = (0.62, 0.82) if prefer_bright else (0.2, 0.8)
        for k, r in enumerate((radius, radius * 2, radius * 3)):
            y0, y1 = max(0, cy - r), min(self.h, cy + r + 1)
            x0, x1 = max(0, cx - r), min(self.w, cx + r + 1)
            px = self.arr[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
            sh = self.shadow[y0:y1, x0:x1].reshape(-1)
            if len(px) and (~sh).sum() >= max(3, int(0.25 * len(px))):
                res = self._pick(px, sh, *band)
                return self._finish(res[0], res[1], "sunlit" if k == 0 else "sunlit_expanded")
        res = self._pick(px, sh, *band, min_sunlit=1.01)
        if res is None:
            return self._finish(np.array([128, 128, 128]), 0.0, "empty")
        return self._finish(res[0], res[1], res[2])

    def _poly_mask(self, poly_px) -> tuple[np.ndarray, int, int] | None:
        xs = [p[0] for p in poly_px]
        ys = [p[1] for p in poly_px]
        x0, x1 = max(0, int(math.floor(min(xs)))), min(self.w, int(math.ceil(max(xs))) + 1)
        y0, y1 = max(0, int(math.floor(min(ys)))), min(self.h, int(math.ceil(max(ys))) + 1)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        m = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(m).polygon([(p[0] - x0, p[1] - y0) for p in poly_px], fill=255)
        return np.asarray(m) > 127, x0, y0

    def sample_poly_sunlit(self, poly_px):
        if not poly_px or len(poly_px) < 3:
            return self._finish(np.array([128, 128, 128]), 0.0, "empty")
        pm = self._poly_mask(poly_px)
        if pm is None or not pm[0].any():
            cx = sum(p[0] for p in poly_px) / len(poly_px)
            cy = sum(p[1] for p in poly_px) / len(poly_px)
            return self.sample_patch(cx, cy, radius=3, prefer_bright=True)
        mask, x0, y0 = pm
        hh, ww = mask.shape
        px = self.arr[y0:y0 + hh, x0:x0 + ww][mask].astype(np.float32)
        sh = self.shadow[y0:y0 + hh, x0:x0 + ww][mask]
        res = self._pick(px, sh, 0.45, 0.85, min_sunlit=0.15)
        return self._finish(*res)

    def sample_polyline_asphalt(self, line_px):
        pts = []
        for i in range(len(line_px) - 1):
            (ax, ay), (bx, by) = line_px[i], line_px[i + 1]
            n = max(2, int(math.hypot(bx - ax, by - ay) / 6.0))
            for k in range(n + 1):
                t = k / n
                pts.append((int(round(ax + t * (bx - ax))), int(round(ay + t * (by - ay)))))
        pts = [(max(0, min(self.w - 1, x)), max(0, min(self.h - 1, y))) for x, y in pts]
        if not pts:
            return self._finish(np.array([110, 109, 110]), 0.0, "empty")
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        px = self.arr[ys, xs].astype(np.float32)
        sh = self.shadow[ys, xs]
        res = self._pick(px, sh, 0.30, 0.60, min_sunlit=0.2)
        return self._finish(*res)


# ---------------------------------------------------------------------------------------------------
# Ground cover
# ---------------------------------------------------------------------------------------------------

def _cell_class(rgb: np.ndarray, luma_std: float, shadow_frac: float) -> str:
    if shadow_frac > 0.55:
        return "shadow"
    r, g, b = (float(v) for v in rgb)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    mx, mn = max(r, g, b), min(r, g, b)
    sat = 0.0 if mx <= 0 else (mx - mn) / mx
    # Calibrated on bx_rpt 2024 leaf-off tiles: woodland floor / leaf litter is purple-brown with green
    # the weakest channel ((r+b)/2 - g >= 8); asphalt and concrete are near-neutral; terracotta pavers
    # are red but far more saturated (> 0.32) than litter or mulch; dormant turf keeps g >= r and g >> b.
    g_deficit = 0.5 * (r + b) - g
    if (g > r + 2 and g > b + 8) or (g >= r - 8 and g > b + 10 and sat > 0.12 and lum < 170 and luma_std > 4.0):
        return "turf"
    if lum < 125 and sat < 0.32 and (g_deficit >= 8.0 or (r > g + 6 and g > b + 2 and sat > 0.12)):
        return "soil"
    return "paved"


def classify_ground_cover(img: ShadowAwareImage, exclude_polys_px: list, exclude_lines_px: list,
                          core_px: tuple[float, float, float, float], m_per_px: float) -> dict[str, Any]:
    """Classify the open ground of a tile's core window into paved / turf / soil / shadow.

    `exclude_polys_px`: footprints already described elsewhere (buildings, water, pools).
    `exclude_lines_px`: (polyline_px, width_px) roadbeds.
    Returns {"fractions": {...}, "components": [{"class", "poly_px", "area_m2", "rgb"}...]}.
    """
    from shapely.geometry import box
    from shapely.ops import unary_union

    ex = Image.new("L", (img.w, img.h), 0)
    d = ImageDraw.Draw(ex)
    for poly in exclude_polys_px:
        if len(poly) >= 3:
            d.polygon([tuple(p) for p in poly], fill=255)
    for line, width in exclude_lines_px:
        if len(line) >= 2:
            d.line([tuple(p) for p in line], fill=255, width=max(1, int(round(width))))
    excl = np.asarray(ex) > 127

    cell = max(4, int(round(GROUND_CELL_M / m_per_px)))
    x0, y0, x1, y1 = (int(round(v)) for v in core_px)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(img.w, x1), min(img.h, y1)
    cells: dict[str, list] = {c: [] for c in GROUND_CLASSES}
    rgb_acc: dict[str, list] = {c: [] for c in GROUND_CLASSES}
    for cy in range(y0, y1, cell):
        for cx in range(x0, x1, cell):
            ey, ex_ = min(y1, cy + cell), min(x1, cx + cell)
            valid = ~excl[cy:ey, cx:ex_]
            if valid.mean() < 0.5:
                continue
            px = img.arr[cy:ey, cx:ex_][valid].astype(np.float32)
            sh = img.shadow[cy:ey, cx:ex_][valid]
            sf = float(sh.mean())
            sun = px[~sh] if (~sh).sum() >= 4 else np.clip(px * img.shadow_gain, 0, 255)
            lstd = float(_luma(sun).std()) if len(sun) > 3 else 0.0
            cls = _cell_class(np.median(sun, axis=0), lstd, sf)
            cells[cls].append(box(cx, cy, ex_, ey))
            rgb_acc[cls].append(np.median(sun, axis=0))
    total = sum(len(v) for v in cells.values())
    fractions = {c: (round(len(cells[c]) / total, 3) if total else 0.0) for c in GROUND_CLASSES}
    comps = []
    px_area_m2 = m_per_px * m_per_px
    for cls in GROUND_CLASSES:
        if not cells[cls]:
            continue
        u = unary_union(cells[cls])
        geoms = list(u.geoms) if hasattr(u, "geoms") else [u]
        mean_rgb = np.mean(rgb_acc[cls], axis=0)
        for g in geoms:
            area = g.area * px_area_m2
            if area < GROUND_MIN_AREA_M2:
                continue
            gs = g.simplify(cell * 0.5, preserve_topology=True)
            comps.append({"class": cls, "poly_px": [[round(x, 1), round(y, 1)] for x, y in list(gs.exterior.coords)[:-1]],
                          "holes": len(gs.interiors), "area_m2": round(area, 1),
                          "rgb": [int(round(v)) for v in mean_rgb]})
    comps.sort(key=lambda c: (-c["area_m2"], c["class"]))
    return {"cell_m": GROUND_CELL_M, "fractions": fractions, "cells": total, "components": comps}


GROUND_LABELS = {
    "paved": ("Paved Yard / Hardscape", "Weathered Concrete / Asphalt", "Flat concrete or asphalt open ground", 0.84),
    "turf": ("Turf / Lawn (Leaf-Off)", "Olive-Tan Dormant Turf", "Lawn or grass verge; spring leaf-off, green in summer", 0.92),
    "soil": ("Bare Soil / Leaf Litter / Mulch", "Brown Soil / Leaf Litter", "Exposed soil, woodland leaf litter, mulch beds, worn dirt paths", 0.93),
    "shadow": ("Shadowed Ground (Cover Unknown)", "Shadow-Occluded Ground", "Ground hidden by building/tree shadow in the ortho", 0.88),
}


# ---------------------------------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------------------------------

class NamedRoadIndex:
    """Nearest named road / containing named park for unnamed footways, cycleways and service roads."""

    def __init__(self, roads: list[dict], parks: list[dict]):
        from shapely.geometry import LineString, Polygon
        from shapely.strtree import STRtree

        self.lines, self.names = [], []
        for rd in roads:
            pts = rd.get("pts") or []
            nm = (rd.get("name") or "").strip()
            if nm and len(pts) >= 2 and rd.get("highway") not in ("footway", "path", "steps", "cycleway", "service"):
                self.lines.append(LineString(pts))
                self.names.append(nm)
        self.tree = STRtree(self.lines) if self.lines else None
        self.parks = []
        for pk in parks:
            nm = (pk.get("name") or "").strip()
            ring = pk.get("ring") or []
            if nm and len(ring) >= 3:
                p = Polygon(ring)
                self.parks.append((p if p.is_valid else p.buffer(0), nm))

    def label(self, x: float, y: float, kind: str, max_d: float = 90.0) -> str | None:
        from shapely.geometry import Point

        pt = Point(x, y)
        for poly, nm in self.parks:
            if poly.contains(pt):
                return f"{nm} {kind}"
        if self.tree is None:
            return None
        i = self.tree.nearest(pt)
        if i is None or self.lines[i].distance(pt) > max_d:
            return None
        return f"{kind} off {self.names[i]}"


BLDG_CLASS_WORDS = {
    "A": "One-Family House", "B": "Two-Family House", "C": "Walk-Up Apartments", "D": "Elevator Apartments",
    "E": "Warehouse", "F": "Factory", "G": "Garage", "H": "Hotel", "I": "Health Facility",
    "J": "Theatre", "K": "Retail Building", "L": "Loft Building", "M": "House of Worship",
    "N": "Asylum / Home", "O": "Office Building", "P": "Assembly Hall", "Q": "Recreation Building",
    "R": "Condominium", "S": "Mixed Residential / Retail", "T": "Transportation Facility",
    "U": "Utility Building", "V": "Vacant Land", "W": "School / Educational", "Y": "Government Building",
    "Z": "Miscellaneous Building",
}


def building_label(address: str, floors: int, h_m: float, bldg_class: str, bin_: str, year: int | None) -> str:
    typ = BLDG_CLASS_WORDS.get((bldg_class or "")[:1].upper(), "Building")
    parts = [f"{floors}-Story {typ}"]
    if bldg_class:
        parts.append(bldg_class)
    if year:
        parts.append(str(year))
    head = address.strip().title() if address else f"BIN {bin_}" if bin_ else "Unaddressed Lot"
    return f"{head} — {' · '.join(parts)} ({h_m:.0f}m)"


def load_building_catalog(*paths: Path) -> dict[str, dict]:
    """bin -> catalog row (first existing colour catalog wins)."""
    for p in paths:
        if p and p.is_file():
            doc = json.loads(p.read_text(encoding="utf-8"))
            out = {}
            for b in doc.get("buildings") or []:
                if b.get("bin"):
                    out[str(b["bin"])] = b
                if b.get("building_id"):
                    out.setdefault(f"id:{b['building_id']}", b)
            return out
    return {}


def relabel_building_item(it: dict, cat_row: dict) -> bool:
    """Rename a building_structure item from its catalog row and swap in the catalog facade colour."""
    fl = int(cat_row.get("floors") or 1)
    h_m = float(cat_row.get("height_m") or 0.0) or fl * 3.2
    yb = cat_row.get("year_built") or None
    old = it.get("name", "")
    tail = old.split(") — ", 1)[1] if ") — " in old else ""
    name = building_label(cat_row.get("address") or "", fl, h_m, cat_row.get("bldg_class") or "",
                          str(cat_row.get("bin") or ""), yb)
    it["name"] = f"{name} — {tail}" if tail else name
    it["address"] = cat_row.get("address") or ""
    it["bin"] = str(cat_row.get("bin") or "")
    it["bbl"] = str(cat_row.get("bbl") or "")
    it["bldg_class"] = cat_row.get("bldg_class") or ""
    fac = cat_row.get("facade") or {}
    if fac.get("hex"):
        for ly in it.get("layers") or []:
            if "Facade" in str(ly.get("part", "")):
                ly["hex"] = fac["hex"]
                if fac.get("color_name"):
                    ly["color_name"] = fac["color_name"]
        it["facade_hex"] = fac["hex"]
        it["facade_source"] = fac.get("source") or ""
    return True


def relabel_atlas_with_catalog(merged_path: Path, catalog: dict[str, dict]) -> dict[str, int]:
    """Patch every building item (tiles + canonical features) in a merged atlas JSON."""
    if not merged_path.is_file() or not catalog:
        return {"relabelled": 0, "unmatched": 0}
    doc = json.loads(merged_path.read_text(encoding="utf-8"))
    n_ok = n_miss = 0

    def visit(items):
        nonlocal n_ok, n_miss
        for it in items or []:
            if it.get("cat") != "building_structure":
                continue
            row = catalog.get(str(it.get("bin") or it.get("src_key", "").removeprefix("bin:")))
            if row is None and it.get("src_key", "").startswith("id:"):
                row = catalog.get(it["src_key"])
            if row is None:
                row = _nearest_catalog_row(it, catalog)
            if row is None:
                n_miss += 1
                continue
            relabel_building_item(it, row)
            n_ok += 1

    for t in doc.get("atlas_tiles") or []:
        visit(t.get("items"))
    visit(doc.get("features"))
    doc.setdefault("quality", {})["building_labels"] = {"relabelled": n_ok, "unmatched": n_miss}
    merged_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return {"relabelled": n_ok, "unmatched": n_miss}


def _nearest_catalog_row(it: dict, catalog: dict[str, dict], max_d: float = 6.0) -> dict | None:
    xy = it.get("blender_xy_m")
    if not xy:
        return None
    best, bd = None, max_d
    for k, row in catalog.items():
        if k.startswith("id:"):
            continue
        c = row.get("center_blender_en_m")
        if c:
            d = math.dist(xy, c)
            if d < bd:
                best, bd = row, d
    return best


# ---------------------------------------------------------------------------------------------------
# Cross-tile dedupe
# ---------------------------------------------------------------------------------------------------

DEDUP_RADIUS_M = {"light_pole": 3.0, "bench_prop": 2.5, "fence_gate": 6.0, "stair_ramp": 6.0,
                  "road_marking": 8.0, "vegetation_tree": 8.0, "court_sport": 6.0, "waterfront_pool": 12.0,
                  "surface_color": 4.0}


def _extent(it: dict) -> float:
    if it.get("blender_poly_m"):
        p = it["blender_poly_m"]
        return abs(sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))) * 0.5
    if it.get("blender_line_m"):
        ln = it["blender_line_m"]
        return sum(math.dist(ln[i], ln[i + 1]) for i in range(len(ln) - 1))
    return float(len(it.get("blender_points_m") or [])) or 1.0


def _name_key(it: dict) -> str:
    return str(it.get("name", "")).split(" (")[0].split(" — ")[0].strip().lower()


def dedupe_atlas_tiles(tiles: list[dict], full_rings: dict[str, list] | None = None) -> tuple[list[dict], dict[str, int]]:
    """Mark cross-tile duplicates (`duplicate_of`) and return canonical features.

    Objects with a `src_key` (buildings by BIN/id, ground cover by tile) group on it; everything else
    groups on (category, base name) within a per-category radius. The canonical copy is the one with the
    most visible extent; buildings then get their full, unclipped footprint (`full_rings`).
    """
    groups: list[list[tuple[dict, dict]]] = []
    by_key: dict[tuple, int] = {}
    for t in tiles:
        for it in t.get("items") or []:
            it["uid"] = f"{t.get('tile_id')}:{it.get('id')}"
            it.pop("duplicate_of", None)
            sk = it.get("src_key")
            if sk:
                key = (it["cat"], sk)
                if key in by_key:
                    groups[by_key[key]].append((t, it))
                else:
                    by_key[key] = len(groups)
                    groups.append([(t, it)])
                continue
            rad = DEDUP_RADIUS_M.get(it["cat"], 4.0)
            nk = _name_key(it)
            hit = None
            for gi in by_key.get(("~", it["cat"], nk), []):
                g0 = groups[gi][0][1]
                if math.dist(g0["blender_xy_m"], it["blender_xy_m"]) < rad:
                    hit = gi
                    break
            if hit is None:
                by_key.setdefault(("~", it["cat"], nk), []).append(len(groups))
                groups.append([(t, it)])
            else:
                groups[hit].append((t, it))
    features = []
    dup = 0
    for g in groups:
        g.sort(key=lambda ti: (-_extent(ti[1]), ti[1]["uid"]))
        canon = g[0][1]
        for _, other in g[1:]:
            other["duplicate_of"] = canon["uid"]
            dup += 1
        feat = {k: v for k, v in canon.items() if k not in ("xy", "poly", "line", "points", "pill_box")}
        feat["tiles"] = sorted({ti[0].get("tile_id") for ti in g})
        sk = canon.get("src_key")
        if full_rings and sk in full_rings:
            feat["blender_poly_m"] = [[round(p[0], 2), round(p[1], 2)] for p in full_rings[sk]]
            feat["footprint"] = "full"
        features.append(feat)
    features.sort(key=lambda f: (f["cat"], f["uid"]))
    return features, {"tile_items": sum(len(g) for g in groups), "unique_features": len(features), "duplicates_marked": dup}


# ---------------------------------------------------------------------------------------------------
# Audit (used by tests and the run report)
# ---------------------------------------------------------------------------------------------------

def audit_merged(doc: dict) -> dict[str, Any]:
    items = [it for t in doc.get("atlas_tiles") or [] for it in t.get("items") or []]
    by_method: dict[str, int] = {}
    for it in items:
        m = (it.get("sample_quality") or {}).get("method", "fixed")
        by_method[m] = by_method.get(m, 0) + 1
    unnamed = sum(1 for it in items if str(it.get("name", "")).startswith("Unnamed"))
    generic = sum(1 for it in items if it.get("cat") == "building_structure" and "Residential/Civic Building" in it.get("name", ""))
    gc = {c: 0 for c in GROUND_CLASSES}
    for t in doc.get("atlas_tiles") or []:
        for c in (t.get("ground_cover") or {}).get("components") or []:
            gc[c["class"]] += 1
    return {"items": len(items), "unique_features": len(doc.get("features") or []),
            "duplicates_marked": sum(1 for it in items if it.get("duplicate_of")),
            "sample_methods": by_method, "unnamed_labels": unnamed, "generic_building_labels": generic,
            "ground_cover_components": gc}
