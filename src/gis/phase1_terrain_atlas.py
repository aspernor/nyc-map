r"""Phase 1 QA atlas: Blender Workbench blind-probe renders of the COMPILED sectors + macro maps -> multi-page PDF.

Pages 1-3: hillshade + slope / road cross-slope heatmap, anomaly + probe index map (every PROBE_### and ANOM_####
plotted by id), six landmass oblique overviews. Section A: the 45 mandatory probes, 3 x 2 per page, oblique views
aimed perpendicular to the coast / seam / fall line. Section B: every anomaly cluster, worst first. Over 300
images the atlas is also split into phase1_terrain_qa_partNN.pdf files.
"""
from __future__ import annotations

import json
import math
import pickle
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from src.gis import phase1_grid as G
from src.gis import phase1_terrain_compiler as C
from src.gis import phase1_terrain_qa as Q

OUT = Path(r"D:\nyc-map-build\atlas\phase1_terrain")
QA = OUT / "qa"
SHOTS = QA / "shots"
NPZ = C.CACHE / "render_npz"
BLENDER = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "phase1_terrain_blender.py"
MAT_RGB = {"grass": (0.42, 0.55, 0.30), "rock": (0.55, 0.50, 0.45), "concrete": (0.72, 0.71, 0.68),
           "sand": (0.86, 0.79, 0.58), "mud": (0.36, 0.40, 0.42)}
FAIL_RGB = (0.95, 0.08, 0.10)
GEO_RGB = (1.0, 0.62, 0.05)
PANEL = (960, 540)
SPLIT_AT = 300


# ================================================================================================ meshes
def highlight_masks(res: dict[str, Any], fields) -> tuple[np.ndarray, np.ndarray]:
    fail = np.zeros((G.NY, G.NX), bool)
    geo = np.zeros((G.NY, G.NX), bool)
    for a in res["anomalies"]:
        v = fields.get(f"v_{a['class']}")
        if v is None:
            continue
        x0, y0, x1, y1 = a["bbox"]
        rs = slice(max(y0 - G.Y0 - 1, 0), y1 - G.Y0 + 2)
        cs = slice(max(x0 - G.X0 - 1, 0), x1 - G.X0 + 2)
        tgt = fail if a["status"] == "COMPILER_FAILURE" else geo
        tgt[rs, cs] |= v[rs, cs]
    fail = G.window_max(fail.astype(np.uint8), 2) > 0
    geo = G.window_max(geo.astype(np.uint8), 2) > 0
    return fail, geo


def build_npz(tiles, res, log=print) -> list[str]:
    fields = dict(np.load(C.CACHE / "qa_fields.npz"))
    fail, geo = highlight_masks(res, fields)
    NPZ.mkdir(parents=True, exist_ok=True)
    out = []
    for t in tiles:
        _, parts = Q.read_dump(C.CACHE / "dump" / "legacy" / f"{t['name']}.ydr.bin")
        used = [m for m in ("grass", "rock", "concrete", "sand", "mud") if m in t["materials"]]
        Vs, Ts, Cs, base = [], [], [], 0
        for p in parts:
            V = p["V"] + np.asarray(t["origin"])
            rgb = np.asarray(MAT_RGB[used[p["tag"]]] if p["tag"] < len(used) else (0.5, 0.5, 0.5))
            col = np.tile(rgb, (len(V), 1))
            r = np.clip(np.round(V[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
            c = np.clip(np.round(V[:, 0] - G.X0).astype(int), 0, G.NX - 1)
            col[geo[r, c]] = GEO_RGB
            col[fail[r, c]] = FAIL_RGB
            Vs.append(V)
            Ts.append(p["T"] + base)
            Cs.append(col)
            base += len(V)
        fp = NPZ / f"{t['name']}.npz"
        np.savez(fp, V=np.concatenate(Vs).astype(np.float32), T=np.concatenate(Ts).astype(np.int32),
                 C=np.concatenate(Cs).astype(np.float32))
        out.append(str(fp))
    log(f"  render meshes: {len(out)} sectors")
    return out


# ================================================================================================ shots
def _z(Zm, x, y):
    r = int(np.clip(round(y - G.Y0), 0, G.NY - 1))
    c = int(np.clip(round(x - G.X0), 0, G.NX - 1))
    return float(Zm[r, c])


def _oblique(Zm, x, y, view_dir, dist, elev_deg, lens=35):
    """Camera `dist` m away (horizontal + vertical), looking along view_dir (unit xy) at (x, y, z)."""
    z = max(_z(Zm, x, y), 0.0)
    vd = np.asarray(view_dir, float)
    vd /= max(np.linalg.norm(vd), 1e-9)
    e = math.radians(elev_deg)
    loc = [x - vd[0] * dist * math.cos(e), y - vd[1] * dist * math.cos(e), z + dist * math.sin(e)]
    return {"loc": loc, "look": [x, y, z], "lens": lens, "res": list(PANEL)}


def aim(F, lines, x, y, r=60):
    """View direction perpendicular to the dominant feature at (x, y): coast (look from the water inland), seam
    (look across the seam), else the fall line (look uphill)."""
    import shapely
    from shapely.geometry import Point

    rr, cc = int(round(y - G.Y0)), int(round(x - G.X0))
    win = (slice(max(rr - r, 0), rr + r + 1), slice(max(cc - r, 0), cc + r + 1))
    own = F["owner"][win]
    land = own > 0
    if land.any() and (~land).any():
        ys, xs = np.nonzero(land)
        yw, xw = np.nonzero(~land)
        v = np.array([xs.mean() - xw.mean(), ys.mean() - yw.mean()])
        if np.linalg.norm(v) > 1e-6:
            return v, "coast"
    p = Point(x, y)
    best, bd = None, 1e9
    for g in lines["adjacency"].values():
        d = g.distance(p)
        if d < bd:
            best, bd = g, d
    if best is not None and bd < r:
        s = best.project(p)
        a = shapely.get_coordinates(best.interpolate(max(s - 3, 0)))[0]
        b = shapely.get_coordinates(best.interpolate(min(s + 3, best.length)))[0]
        t = b - a
        return np.array([-t[1], t[0]]), "seam"
    Z = F["Z"][win].astype(np.float64)
    gy, gx = np.gradient(Z)
    v = np.array([gx.mean(), gy.mean()])
    if np.linalg.norm(v) < 1e-4:
        v = np.array([0.0, 1.0])
    return v, "slope"


def plan_shots(res, F, lines, world) -> list[dict[str, Any]]:
    from shapely.ops import unary_union

    Zm = np.load(C.CACHE / "qa_fields.npz")["Zm"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    shots = []
    for lm, g in world["landmasses"].items():
        x0, y0, x1, y1 = g.bounds
        cx, cy = g.centroid.x, g.centroid.y
        ext = max(x1 - x0, y1 - y0)
        s = _oblique(Zm, cx, cy, (0.35, 1.0), max(ext * 1.15, 250), 38, lens=30)
        s.update({"kind": "overview", "id": f"OVERVIEW_{lm}", "out": str(SHOTS / f"overview_{lm}.png"), "landmass": lm})
        shots.append(s)
    for p in res["probes"]:
        x, y = p["xy"]
        v, feat = aim(F, lines, x, y)
        s = _oblique(Zm, x, y, v, 190, 32)
        s.update({"kind": "probe", "id": p["id"], "out": str(SHOTS / f"{p['id']}.png"), "aim": feat})
        shots.append(s)
    for a in res["anomalies"]:
        x, y = a["worst_xy"]
        v, feat = aim(F, lines, x, y, r=40)
        ext = max(a["bbox"][2] - a["bbox"][0], a["bbox"][3] - a["bbox"][1])
        s = _oblique(Zm, x, y, v, float(np.clip(1.6 * ext + 70, 80, 600)), 35)
        s.update({"kind": "anomaly", "id": a["id"], "out": str(SHOTS / f"{a['id']}.png"), "aim": feat})
        shots.append(s)
    return shots


def render(shots, npz, log=print, batch=120):
    for k in range(0, len(shots), batch):
        job = {"tiles": npz, "shots": [{kk: s[kk] for kk in ("out", "loc", "look", "lens", "res")} for s in shots[k:k + batch]]}
        jp = C.CACHE / f"render_job_{k // batch:03d}.json"
        jp.write_text(json.dumps(job), encoding="utf-8")
        r = subprocess.run([str(BLENDER), "--background", "--factory-startup", "--python", str(SCRIPT), "--", "--job", str(jp)],
                           capture_output=True, text=True)
        tail = [l for l in r.stdout.splitlines() if l.startswith("[blender]")]
        log(f"  blender batch {k // batch}: exit {r.returncode} {' | '.join(tail)}")
        if r.returncode != 0:
            log(r.stdout[-1500:] + r.stderr[-1500:])


# ================================================================================================ maps
def _font(size):
    from PIL import ImageFont
    for f in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def hillshade(Z, step=1.0):
    gy, gx = np.gradient(Z.astype(np.float32), step)
    az, alt = math.radians(315), math.radians(45)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    hs = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(hs, 0, 1)


def map_images(res, F, lines, world, ds=3):
    from PIL import Image, ImageDraw

    Zm = np.load(C.CACHE / "qa_fields.npz")["Zm"]
    owner = F["owner"]
    Zs = Zm[::ds, ::ds]
    land = owner[::ds, ::ds] > 0
    hs = hillshade(Zs, ds)
    # elevation tint
    zt = np.clip(Zs / 60.0, 0, 1)
    landc = np.stack([0.55 + 0.35 * zt, 0.62 + 0.15 * zt, 0.42 + 0.25 * zt], -1)
    water = np.stack([0.30 + 0.0 * zt, 0.45 + 0.0 * zt, 0.62 + 0.0 * zt], -1) * (0.8 + 0.2 * np.clip((Zs + 8) / 8, 0, 1))[..., None]
    base = np.where(land[..., None], landc * (0.35 + 0.65 * hs[..., None]), water)
    img_hs = Image.fromarray((np.clip(base, 0, 1)[::-1] * 255).astype(np.uint8))
    # slope + cross-slope heatmap
    sl = np.load(C.CACHE / "qa_fields.npz")["slope"][::ds, ::ds]
    t = np.clip(sl / 45.0, 0, 1)
    heat = np.stack([np.clip(2 * t, 0, 1), np.clip(2 - 2 * t, 0, 1) * np.clip(2 * t, 0.3, 1), 0.15 * (1 - t)], -1)
    heat = np.where(land[..., None], heat * (0.55 + 0.45 * hs[..., None]), np.array([0.12, 0.16, 0.22]))
    img_sl = Image.fromarray((np.clip(heat, 0, 1)[::-1] * 255).astype(np.uint8))
    d = ImageDraw.Draw(img_sl)
    samples = Q.road_samples(Zm, owner, lines["roads"], step=6.0, road_id=F.get("road_id"))
    for smp in samples:
        for (x, y), cr, on in zip(smp["P"], smp["cross"], smp["on"]):
            if not on:
                continue
            px, py = (x - G.X0) / ds, (G.NY - 1 - (y - G.Y0)) / ds
            col = (40, 200, 255) if cr <= 4 else ((255, 230, 40) if cr <= 8 else (255, 0, 255))
            d.ellipse([px - 1.2, py - 1.2, px + 1.2, py + 1.2], fill=col)
    # index map
    grey = np.where(land, 0.35 + 0.6 * hs, 0.82)
    img_ix = Image.fromarray((np.stack([grey] * 3, -1)[::-1] * 255).astype(np.uint8))
    d = ImageDraw.Draw(img_ix)
    f_small, f_mid = _font(11), _font(15)
    for a in res["anomalies"]:
        x, y = a["worst_xy"]
        px, py = (x - G.X0) / ds, (G.NY - 1 - (y - G.Y0)) / ds
        col = (220, 20, 30) if a["status"] == "COMPILER_FAILURE" else (240, 150, 0)
        d.ellipse([px - 3, py - 3, px + 3, py + 3], fill=col)
        d.text((px + 4, py - 6), a["id"].replace("ANOM_", "A"), fill=col, font=f_small)
    for p in res["probes"]:
        x, y = p["xy"]
        px, py = (x - G.X0) / ds, (G.NY - 1 - (y - G.Y0)) / ds
        ok = p["status"].startswith("PASS")
        col = (0, 120, 255) if ok else (220, 0, 200)
        d.rectangle([px - 4, py - 4, px + 4, py + 4], outline=col, width=2)
        d.text((px + 6, py + 2), p["id"].replace("PROBE_", "P"), fill=col, font=f_mid)
    for im in (img_hs, img_sl, img_ix):
        dd = ImageDraw.Draw(im)
        # 512 m sector grid
        for i in range(G.TI[0], G.TI[-1] + 2):
            px = (i * G.TILE - G.X0) / ds
            dd.line([(px, 0), (px, im.height)], fill=(255, 255, 255), width=1)
        for j in range(G.TJ[0], G.TJ[-1] + 2):
            py = (G.NY - 1 - (j * G.TILE - G.Y0)) / ds
            dd.line([(0, py), (im.width, py)], fill=(255, 255, 255), width=1)
    return img_hs, img_sl, img_ix


FENCE_PX = 4.0


def waterfront_images(F, ds=3, n_close=6):
    """Waterfront plan: edge types (blue esplanade, orange port, yellow beach), real piers (magenta: outline /
    OSM, violet: transplanted real footprints), railings (white), port fence (red) + gates (green), trees, and
    the roads (ring yellow). Returns the overview map and close-ups of the longest esplanade / port runs."""
    from PIL import Image, ImageDraw

    wf = pickle.load(open(C.MASTER / "waterfront.pkl", "rb"))
    plan, feats = wf["plan"], wf["features"]
    lines = pickle.load(open(C.MASTER / "lines.pkl", "rb"))["roads"]
    Z = F["Z"]
    owner = F["owner"]
    TC = {"esplanade": (60, 140, 255), "port": (255, 110, 30), "beach": (255, 215, 0)}

    def draw(x0, y0, x1, y1, s):
        z = np.asarray(Z[int((y0 - G.Y0)):int((y1 - G.Y0)):s, int((x0 - G.X0)):int((x1 - G.X0)):s], float)
        ld = np.asarray(owner[int((y0 - G.Y0)):int((y1 - G.Y0)):s, int((x0 - G.X0)):int((x1 - G.X0)):s]) > 0
        hs = hillshade(z, s)
        g = np.where(ld, 0.45 + 0.5 * hs, 0.0)
        rgb = np.where(ld[..., None], np.stack([g, g, g], -1), np.array([0.22, 0.33, 0.48]))
        sf = np.asarray(F["wf_surface"][int((y0 - G.Y0)):int((y1 - G.Y0)):s, int((x0 - G.X0)):int((x1 - G.X0)):s]) \
            if "wf_surface" in F else np.zeros(z.shape, np.uint8)
        rgb = np.where((sf == 1)[..., None], rgb * np.array([1.0, 0.95, 0.85]) * 1.05, rgb)
        rgb = np.where((sf == 2)[..., None], rgb * 0.8 + 0.12, rgb)
        im = Image.fromarray((np.clip(rgb, 0, 1)[::-1] * 255).astype(np.uint8))
        d = ImageDraw.Draw(im)
        H = im.height
        tf = lambda x, y: ((x - x0) / s, H - 1 - (y - y0) / s)  # noqa: E731
        w = max(1, int(round(3 / s)))
        for c, g_ in lines:
            for gg in getattr(g_, "geoms", [g_]):
                d.line([tf(*p) for p in gg.coords], fill=(250, 230, 80) if c == "coastal_ring" else (200, 200, 200),
                       width=max(1, int(round((18 if c == "coastal_ring" else 10) / s))))
        for sg in plan["segments"]:
            px, py = tf(*sg["xy"])
            d.ellipse([px - 2, py - 2, px + 2, py + 2], fill=TC[sg["type"]])
        for p in plan["piers"]:
            col = (150, 80, 255) if p["source"] == "osm_transplant" else (255, 0, 220)
            for gg in getattr(p["geom"], "geoms", [p["geom"]]):
                d.polygon([tf(*q) for q in gg.exterior.coords], fill=col)
        for g_ in feats["railings"]:
            d.line([tf(*p) for p in g_.coords], fill=(255, 255, 255), width=w)
        for g_ in feats["fences"]:
            d.line([tf(*p) for p in g_.coords], fill=(230, 30, 30), width=w)
        for gt in feats["gates"]:
            px, py = tf(*gt["xy"])
            r = max(3, FENCE_PX / s)
            d.rectangle([px - r, py - r, px + r, py + r], outline=(40, 230, 60), width=max(2, w))
        if s <= 2:
            for x, y in feats["trees"]:
                if x0 <= x <= x1 and y0 <= y <= y1:
                    px, py = tf(x, y)
                    d.ellipse([px - 3 / s * 1.5, py - 3 / s * 1.5, px + 3 / s * 1.5, py + 3 / s * 1.5], fill=(30, 110, 40))
        return im

    over = draw(G.X0, G.Y0, G.X0 + G.NX - 1, G.Y0 + G.NY - 1, ds)
    close = []
    runs = sorted(plan["runs"], key=lambda r: -r["length_m"])
    pick = [r for r in runs if r["type"] == "port"][:2] + [r for r in runs if r["type"] == "beach"][:1]
    pick += [r for r in runs if r["type"] == "esplanade" and r not in pick][: n_close - len(pick)]
    for r in pick:
        sg = plan["segments"][r["seg_idx"][len(r["seg_idx"]) // 2]]
        cx, cy = sg["xy"]
        x0, y0 = max(G.X0, cx - 320), max(G.Y0, cy - 180)
        im = draw(x0, y0, min(G.X0 + G.NX - 1, x0 + 640), min(G.Y0 + G.NY - 1, y0 + 360), 1)
        close.append({"type": r["type"], "length_m": r["length_m"], "xy": [round(cx), round(cy)], "im": im})
    return over, close


# ================================================================================================ PDF
def _page(title, w=2000, h=2000):
    from PIL import Image, ImageDraw
    pg = Image.new("RGB", (w, h), (250, 250, 248))
    d = ImageDraw.Draw(pg)
    d.text((40, 24), title, fill=(20, 20, 20), font=_font(30))
    return pg, d


def _fit(im, w, h):
    from PIL import Image
    r = min(w / im.width, h / im.height)
    return im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)


def grid_pages(items, title, caption_fn):
    """3 rows x 2 columns of 960 x 540 panels per page."""
    from PIL import Image
    pages = []
    for k in range(0, len(items), 6):
        pg, d = _page(f"{title} ({k // 6 + 1}/{-(-len(items) // 6)})")
        for n, it in enumerate(items[k:k + 6]):
            col, row = n % 2, n // 2
            x, y = 26 + col * (PANEL[0] + 22), 80 + row * (PANEL[1] + 100)
            p = Path(it["out"])
            if p.is_file():
                pg.paste(Image.open(p).convert("RGB").resize(PANEL), (x, y))
            else:
                d.rectangle([x, y, x + PANEL[0], y + PANEL[1]], outline=(200, 0, 0), width=3)
                d.text((x + 20, y + 20), "render missing", fill=(200, 0, 0), font=_font(24))
            lines = caption_fn(it)
            for li, ln in enumerate(lines):
                d.text((x, y + PANEL[1] + 6 + li * 22), ln, fill=(25, 25, 25), font=_font(19))
        pages.append(pg)
    return pages


def build_pdf(res, shots, maps, cw, log=print, wf=None) -> dict[str, Any]:
    from PIL import ImageDraw
    img_hs, img_sl, img_ix = maps
    pages = []
    pg, d = _page("Project ROME Phase 1 terrain QA atlas: hillshade (compiled ydr) | slope + road cross-slope")
    half = _fit(img_hs, 960, 1700)
    pg.paste(half, (20, 90))
    pg.paste(_fit(img_sl, 960, 1700), (1010, 90))
    sc = res["scorecard"]
    y = 1810
    d.text((40, y), "Scorecard (compiler failures / real geology clusters): " + ", ".join(
        f"{k} {v['compiler_failures']}/{v['real_geology']}" for k, v in sc.items()), fill=(10, 10, 10), font=_font(18))
    d.text((40, y + 30), "Slope colour 0-45 deg (green -> red). Road dots: cross-slope <= 4 % cyan, <= 8 % yellow, > 8 % magenta. "
           "White lines: 512 m sectors.", fill=(60, 60, 60), font=_font(18))
    acc = res["accuracy"]["ydr_vs_master"]
    d.text((40, y + 60), f"Compiled mesh vs clean DEM: mean {acc['mean_m']} m, p99 {acc['p99_m']} m, max {acc['max_m']} m. "
           f"Tile cracks: ydr {res['tile_cracks']['max_gap_ydr_m']} m, ybn {res['tile_cracks']['max_gap_ybn_m']} m. "
           f"CodeWalker legacy/gen9 ok: {cw['targets']['legacy']['ok']}/{cw['targets']['gen9']['ok']}",
           fill=(10, 10, 10), font=_font(18))
    pages.append(pg)
    pg, d = _page("Anomaly + probe index map (A#### = ANOM_####: red compiler failure, amber real geology; "
                  "P### = PROBE_###: blue pass, magenta fail)")
    pg.paste(_fit(img_ix, 1960, 1880), (20, 90))
    pages.append(pg)
    if wf is not None:
        over, close = wf
        pg, d = _page("Waterfront plan: blue esplanade (stone pavers, railing, tree strip, road inside), orange port "
                      "(apron, fence + gates), yellow beach; magenta real piers, violet transplanted real piers")
        pg.paste(_fit(over, 1960, 1700), (20, 90))
        d.text((40, 1810), "White: water-edge railing (open at pier landings). Red: port fence, green squares: gates. "
               "Yellow road: perimeter ring, moved inside the waterfront band. Grey: other graded roads.",
               fill=(40, 40, 40), font=_font(18))
        pages.append(pg)
        pg, d = _page("Waterfront close-ups (640 x 360 m, 1 m/px; dark green dots: tree row in the planted strip)")
        for n, c in enumerate(close[:6]):
            col, row = n % 2, n // 2
            x, y = 26 + col * (PANEL[0] + 22), 80 + row * (PANEL[1] + 100)
            pg.paste(_fit(c["im"], PANEL[0], PANEL[1]), (x, y))
            d.text((x, y + PANEL[1] + 6), f"{c['type']} run {c['length_m']:.0f} m at ({c['xy'][0]}, {c['xy'][1]})",
                   fill=(25, 25, 25), font=_font(19))
        pages.append(pg)
    ov = [s for s in shots if s["kind"] == "overview"]
    pages += grid_pages(ov, "Landmass oblique overviews (compiled sectors; red = compiler failure, amber = real geology)",
                        lambda s: [s["id"]])
    probes = {p["id"]: p for p in res["probes"]}
    ps = [s for s in shots if s["kind"] == "probe"]

    def cap_probe(s):
        p = probes[s["id"]]
        return [f"{p['id']} | {p['landmass']} | XY ({p['xy'][0]}, {p['xy'][1]}) | Z {p['z_min_m']}-{p['z_max_m']} m | "
                f"Max slope {p['max_slope_deg']} deg | Road cross-slope {p['road_cross_slope_pct']} %",
                f"Status: {p['status']}   (view aimed across the {s['aim']})"]
    pages += grid_pages(ps, "Section A: mandatory blind probes", cap_probe)
    an = {a["id"]: a for a in res["anomalies"]}
    asht = [s for s in shots if s["kind"] == "anomaly"]

    def cap_anom(s):
        a = an[s["id"]]
        return [f"{a['id']} | {a['class']} | {a['landmass']} | XY ({a['worst_xy'][0]}, {a['worst_xy'][1]}) | "
                f"severity {a['severity']} (x{a['score']} threshold) | {a['nodes']} nodes",
                f"Status: {a['status']} (geology fraction {a['geology_fraction']}) | Z {a['z_m']} m, source Z {a['z_src_m']} m"]
    pages += grid_pages(asht, "Section B: anomaly clusters, worst first", cap_anom)
    QA.mkdir(parents=True, exist_ok=True)
    main = QA / "phase1_terrain_qa_atlas.pdf"
    pages[0].save(main, "PDF", resolution=150, save_all=True, append_images=pages[1:])
    n_img = len(ps) + len(asht) + len(ov) + 3 + ((1 + len(wf[1])) if wf is not None else 0)
    parts = []
    if n_img > SPLIT_AT:
        per_page = 6
        pp = SPLIT_AT // per_page
        for k in range(0, len(pages), pp):
            fp = QA / f"phase1_terrain_qa_part{k // pp + 1:02d}.pdf"
            pages[k].save(fp, "PDF", resolution=150, save_all=True, append_images=pages[k + 1:k + pp])
            parts.append(str(fp))
    for f in [main] + [Path(p) for p in parts]:
        log(f"  wrote {f} ({f.stat().st_size // 1024} KB)")
    return {"atlas": str(main), "parts": parts, "pages": len(pages), "images": n_img}


def build_atlas(log=print) -> dict[str, Any]:
    res = json.loads((QA / "phase1_terrain_qa_report.json").read_text(encoding="utf-8"))
    cw = json.loads((QA / "phase1_codewalker_report.json").read_text(encoding="utf-8"))
    tiles = json.loads((C.CACHE / "tiles.json").read_text(encoding="utf-8"))["tiles"]
    F, lines = Q.load_master()
    world = pickle.load(open(C.CACHE / "world_geometry.pkl", "rb"))
    npz = build_npz(tiles, res, log=log)
    shots = plan_shots(res, F, lines, world)
    render(shots, npz, log=log)
    maps = map_images(res, F, lines, world)
    for nm, im in zip(("map_hillshade", "map_slope_crossslope", "map_index"), maps):
        im.save(QA / f"{nm}.png")
    wf = None
    if (C.MASTER / "waterfront.pkl").is_file():
        if "wf_surface" not in F and (C.MASTER / "wf_surface.npy").is_file():
            F["wf_surface"] = np.load(C.MASTER / "wf_surface.npy", mmap_mode="r")
        wf = waterfront_images(F)
        wf[0].save(QA / "map_waterfront.png")
        for k, c in enumerate(wf[1]):
            c["im"].save(QA / f"waterfront_close_{k + 1:02d}_{c['type']}.png")
    out = build_pdf(res, shots, maps, cw, log=log, wf=wf)
    (QA / "atlas_manifest.json").write_text(json.dumps({**out, "shots": len(shots)}, indent=1), encoding="utf-8")
    return out
