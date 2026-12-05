"""Aerial check view of the seam-carved Liberty map (2D atlas only).

Every territory piece of the layout shows the real orthophoto of the ground it was cut from,
moved by the same exact 1:1 offset as its streets. So the photo under a road is the real
place that road comes from: real LION / NJOGIS streets line up with real streets in the photo,
and anything drawn in magenta or yellow (seam avenues, coastal ring, links, bridge spans) is
an added stitch, not a real New York road.

Imagery (public, no key): New York State ITS 2022 orthoimagery (covers NYC) and NJOGIS
Natural Color 2020 for New Jersey. Requests are 800 m real-world chunks, cached on D:.
"""
from __future__ import annotations

import json
import math
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from rasterio.warp import transform as crs_transform

AERIAL_CACHE = Path(r"D:\nyc-map-build\cache\aerial")
CHUNK_M = 800.0
CHUNK_PX = 1024
RES_M = 1.25
USER_AGENT = "nyc-map-world-atlas/1.0 (public open-data client)"
MAX_WORKERS = 2
SOURCES = {
    "nys": ("https://orthos.its.ny.gov/arcgis/rest/services/wms/2022/MapServer/export?"
            "bbox={x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}&bboxSR=3857&imageSR=3857&size={n},{n}&format=jpg&f=image"),
    "nj": ("https://img.nj.gov/imagerywms/Natural2020?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&LAYERS=Natural2020"
           "&STYLES=&SRS=EPSG:3857&BBOX={x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}&WIDTH={n}&HEIGHT={n}&FORMAT=image/jpeg"),
}
SOURCE_CREDIT = "Imagery: NYS ITS Geospatial Services 2022 (NYC) \u00b7 NJOGIS Natural Color 2020 (NJ)"

WATER = (34, 52, 66)
REAL_ROAD = (0, 225, 255, 165)
SYNTH_COLORS = {
    "seam_avenue": (255, 40, 200, 255),
    "seam_link": (255, 40, 200, 255),
    "coastal_ring": (255, 120, 0, 255),
    "ring_link": (255, 120, 0, 255),
    "grid_connector": (255, 30, 30, 255),
    "expressway_stitch": (255, 30, 30, 255),
    "bridge_approach": (255, 230, 0, 255),
    "bridge": (255, 230, 0, 255),
    "tunnel": (255, 230, 0, 255),
}
SYNTH_LABELS = [
    ("seam_avenue", "Seam avenue (stitches two cut-out areas)"),
    ("coastal_ring", "Coastal ring avenue (new shoreline road)"),
    ("grid_connector", "Grid connector / expressway stitch"),
    ("bridge", "Bridge / tunnel span + approach (real crossing, re-placed)"),
]


def _chunk_path(src: str, i: int, j: int) -> Path:
    return AERIAL_CACHE / f"{src}_{int(CHUNK_M)}_{i}_{j}.jpg"


def _chunk_bbox3857(i: int, j: int) -> tuple[float, float, float, float]:
    x0, y0 = i * CHUNK_M - 20.0, j * CHUNK_M - 20.0
    x1, y1 = (i + 1) * CHUNK_M + 20.0, (j + 1) * CHUNK_M + 20.0
    xs, ys = crs_transform("EPSG:32618", "EPSG:3857", [x0, x1, x1, x0], [y0, y0, y1, y1])
    return min(xs), min(ys), max(xs), max(ys)


def _fetch(src: str, i: int, j: int) -> bool:
    p = _chunk_path(src, i, j)
    if p.exists() and p.stat().st_size > 2000:
        return False
    x0, y0, x1, y1 = _chunk_bbox3857(i, j)
    url = SOURCES[src].format(x0=x0, y0=y0, x1=x1, y1=y1, n=CHUNK_PX)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                body = r.read()
                if not r.headers.get("Content-Type", "").startswith("image/"):
                    raise RuntimeError(f"not an image: {body[:120]!r}")
            p.write_bytes(body)
            return True
        except Exception:  # noqa: BLE001 - retried, then re-raised
            if attempt == 3:
                raise
            time.sleep(2.0 * (attempt + 1))
    return False


def _rasterize(g: Any, x0: float, y1: float, W: int, H: int) -> np.ndarray:
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)

    def px(coords):
        return [((x - x0) / RES_M, (y1 - y) / RES_M) for x, y in coords]

    for p in getattr(g, "geoms", [g]):
        if p.is_empty or p.geom_type != "Polygon":
            continue
        d.polygon(px(p.exterior.coords), fill=1)
        for r in p.interiors:
            d.polygon(px(r.coords), fill=0)
    return np.asarray(m, dtype=bool)


def render_aerial_check(lay: Any, world: dict[str, Any], out_path: Path, *, log=print) -> dict[str, Any]:
    AERIAL_CACHE.mkdir(parents=True, exist_ok=True)
    island = world["island"]
    bx0, by0, bx1, by1 = island.bounds
    x0, y0, x1, y1 = bx0 - 120.0, by0 - 120.0, bx1 + 120.0, by1 + 120.0
    W, H = int(math.ceil((x1 - x0) / RES_M)), int(math.ceil((y1 - y0) / RES_M))
    img = np.empty((H, W, 3), dtype=np.uint8)
    img[:] = WATER
    land_mask = _rasterize(island, x0, y1, W, H)
    img[land_mask] = (90, 90, 90)

    pieces = world["pieces"]
    plan = []
    need: set[tuple[str, int, int]] = set()
    for pc in pieces:
        mask = _rasterize(pc["geom"], x0, y1, W, H)
        rr, cc = np.nonzero(mask)
        if len(rr) == 0:
            continue
        lx = x0 + (cc + 0.5) * RES_M
        ly = y1 - (rr + 0.5) * RES_M
        rx, ry = lx - pc["off"][0], ly - pc["off"][1]
        src = "nj" if pc["lm"] == "new_jersey" else "nys"
        ci = np.floor(rx / CHUNK_M).astype(int)
        cj = np.floor(ry / CHUNK_M).astype(int)
        need.update((src, int(a), int(b)) for a, b in set(zip(ci.tolist(), cj.tolist())))
        plan.append((rr, cc, rx, ry, src, ci, cj))
    t0 = time.time()
    todo = sorted(k for k in need if not (_chunk_path(*k).exists() and _chunk_path(*k).stat().st_size > 2000))
    log(f"  aerial: {len(need)} chunks needed, {len(todo)} to download")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        list(ex.map(lambda k: _fetch(*k), todo))
    dl_mb = sum(_chunk_path(*k).stat().st_size for k in need) / 1e6
    log(f"  aerial: chunks ready ({dl_mb:.1f} MB cached) in {time.time() - t0:.0f}s")

    cache: dict[tuple[str, int, int], tuple[np.ndarray, tuple[float, float, float, float]]] = {}
    for rr, cc, rx, ry, src, ci, cj in plan:
        mx, my = crs_transform("EPSG:32618", "EPSG:3857", rx.tolist(), ry.tolist())
        mx, my = np.asarray(mx), np.asarray(my)
        keys = ci * 100000 + cj
        for key in np.unique(keys):
            sel = keys == key
            k = (src, int(ci[sel][0]), int(cj[sel][0]))
            if k not in cache:
                cache[k] = (np.asarray(Image.open(_chunk_path(*k)).convert("RGB")), _chunk_bbox3857(k[1], k[2]))
            arr, (bx0_, by0_, bx1_, by1_) = cache[k]
            n = arr.shape[0]
            px = np.clip(((mx[sel] - bx0_) / (bx1_ - bx0_) * n).astype(int), 0, n - 1)
            py = np.clip(((by1_ - my[sel]) / (by1_ - by0_) * n).astype(int), 0, n - 1)
            img[rr[sel], cc[sel]] = arr[py, px]
        if len(cache) > 40:
            cache.clear()

    out = Image.fromarray(img).convert("RGBA")
    ov = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    def pts(ln):
        return [((x - x0) / RES_M, (y1 - y) / RES_M) for x, y in ln.coords]

    # piece borders (where one cut-out area meets the next) - thin white
    for pc in pieces:
        for p in getattr(pc["geom"], "geoms", [pc["geom"]]):
            d.line(pts(p.exterior), fill=(255, 255, 255, 70), width=1)
    real = world["road_origin"]["real"]
    for k in ("tier_a_local", "tier_b_local", "arterial", "expressway", "ramp"):
        for ln in real.get(k, []):
            d.line(pts(ln), fill=REAL_ROAD, width=1 if k in ("tier_a_local", "tier_b_local") else 2)
    for z in lay.zone_polys:
        g = lay.zone_layout_poly(z)
        for p in getattr(g, "geoms", [g]):
            d.line(pts(p.exterior), fill=(110, 255, 110, 230), width=3)
    synth = world["road_origin"]["synthetic"]
    for k, lines in synth.items():
        col = SYNTH_COLORS.get(k, (255, 0, 255, 255))
        w = 4 if k in ("bridge", "tunnel") else 3
        for ln in lines:
            d.line(pts(ln), fill=col, width=w)
    out = Image.alpha_composite(out, ov)

    # legend
    try:
        from src.gis.world_atlas_render import font
        f_t, f_b = font(34), font(22, "SemiBold")
    except Exception:  # noqa: BLE001 - fall back to PIL's bitmap font
        f_t = f_b = None
    lg = ImageDraw.Draw(out)
    real_km = sum(ln.length for k in ("tier_a_local", "tier_b_local", "arterial", "expressway", "ramp")
                  for ln in real.get(k, [])) / 1000.0
    synth_km = {k: sum(ln.length for ln in v) / 1000.0 for k, v in synth.items()}
    rows = [
        ("PROJECT ROME \u00b7 AERIAL CHECK (real ground under every 1:1 area)", None, f_t),
        (f"Cyan = real NYC LION / NJOGIS road, drawn 1:1 on its own photo ({real_km:.0f} km)", REAL_ROAD, f_b),
        ("Green outline = turf / hub / safe zone", (110, 255, 110, 255), f_b),
        ("Thin white = border between cut-out areas (photo jumps here)", (255, 255, 255, 200), f_b),
    ]
    groups = {"seam_avenue": ("seam_avenue", "seam_link"), "coastal_ring": ("coastal_ring", "ring_link"),
              "grid_connector": ("grid_connector", "expressway_stitch"),
              "bridge": ("bridge", "tunnel", "bridge_approach")}
    for key, label in SYNTH_LABELS:
        km = sum(synth_km.get(k, 0.0) for k in groups[key])
        rows.append((f"ADDED (not a real road): {label} - {km:.1f} km", SYNTH_COLORS[key], f_b))
    rows.append((SOURCE_CREDIT, None, f_b))
    bw, bh = 1380, 40 + 44 * len(rows)
    lg.rectangle((30, 30, 30 + bw, 30 + bh), fill=(12, 14, 18, 235))
    y = 48
    for text, col, f in rows:
        if col is not None:
            lg.line((52, y + 14, 110, y + 14), fill=col, width=6)
            lg.text((126, y), text, fill=(235, 238, 240), font=f)
        else:
            lg.text((52, y), text, fill=(235, 238, 240), font=f)
        y += 44
    out = out.convert("RGB")
    out.save(out_path, quality=90)
    log(f"  wrote aerial check -> {out_path} ({W}x{H}px, {RES_M} m/px)")
    return {
        "path": str(out_path),
        "pixels": [W, H],
        "metres_per_px": RES_M,
        "canvas_m": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
        "imagery_chunks": len(need),
        "imagery_cache_mb": round(dl_mb, 1),
        "real_road_km": round(real_km, 1),
        "added_road_km": {k: round(v, 2) for k, v in synth_km.items()},
        "credit": SOURCE_CREDIT,
    }


if __name__ == "__main__":  # pragma: no cover - manual run on a pickled world
    import pickle
    import sys

    d = pickle.load(open(sys.argv[1], "rb"))
    rep = render_aerial_check(d["lay"], d["world"], Path(sys.argv[2]))
    print(json.dumps(rep, indent=1))
