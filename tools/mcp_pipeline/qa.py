"""QA readers for the Phase 1 loop: scorecard, anomalies, probes, iteration log, waterfront plan, a numeric probe of
the master grids, and a hillshade crop render of any XY box with edges / piers / roads / anomalies drawn."""
from __future__ import annotations

import io
import json
import math
import pickle
import shutil
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from tools.mcp_pipeline.config import (BACKUPS, CW_REPORT, ITER_LOG, MASTER, QA_FIELDS, QA_REPORT, RENDERS,
                                       WATERFRONT_PLAN, ensure_dirs)

# grid constants mirror src/gis/phase1_grid.py (imported lazily so cheap readers stay cheap)


def _G():
    from src.gis import phase1_grid as G
    return G


def _load(p: Path) -> Any:
    if not p.is_file():
        raise FileNotFoundError(f"{p} does not exist yet (run the build / QA stage first)")
    return json.loads(p.read_text(encoding="utf-8"))


def _mtime(p: Path) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime)) if p.exists() else "missing"


# ================================================================================================ scorecard
def _fmt_scorecard(rep: dict[str, Any]) -> dict[str, str]:
    sc = {k: f"{v['compiler_failures']}F/{v['real_geology']}G" for k, v in rep["scorecard"].items()}
    pr = rep.get("probes", [])
    sc["probes"] = f"{sum(1 for p in pr if str(p.get('status', '')).startswith('PASS'))}/{len(pr)}"
    return sc


def _parse_fg(s: str) -> tuple[int, int] | None:
    try:
        f, g = s.split("/")
        return int(f.rstrip("F")), int(g.rstrip("G"))
    except Exception:  # noqa: BLE001
        return None


def scorecard() -> dict[str, Any]:
    """Current scorecard + totals, accuracy, cracks, probe pass count and the delta vs the last logged iteration."""
    rep = _load(QA_REPORT)
    sc = rep["scorecard"]
    tot_f = sum(v["compiler_failures"] for v in sc.values())
    tot_g = sum(v["real_geology"] for v in sc.values())
    out = {"report": str(QA_REPORT), "report_modified": _mtime(QA_REPORT), "scorecard": sc,
           "compiler_failures_total": tot_f, "real_geology_total": tot_g, "compact": _fmt_scorecard(rep),
           "accuracy": rep.get("accuracy"), "tile_cracks": {k: v for k, v in (rep.get("tile_cracks") or {}).items()
                                                           if not isinstance(v, list)},
           "thresholds": rep.get("thresholds"), "goal": "every class at 0F (compiler failures); G = real geology"}
    rs = rep.get("road_stats")
    if rs is not None:
        out["road_stats"] = rs if len(json.dumps(rs)) < 6000 else {"note": "large; see qa_report_section('road_stats')"}
    log = json.loads(ITER_LOG.read_text(encoding="utf-8")) if ITER_LOG.is_file() else []
    if log:
        last = log[-1]
        delta = {}
        for k, v in out["compact"].items():
            a, b = _parse_fg(last.get("scorecard", {}).get(k, "")), _parse_fg(v)
            if a and b:
                delta[k] = {"F": b[0] - a[0], "G": b[1] - a[1]}
        out["vs_last_logged_iteration"] = {"iteration": last.get("iteration"), "title": last.get("title"),
                                           "scorecard": last.get("scorecard"), "delta": delta}
    if CW_REPORT.is_file():
        cw = _load(CW_REPORT)
        out["codewalker"] = {"ok": cw.get("ok"), "legacy_ok": cw["targets"]["legacy"]["ok"],
                             "gen9_ok": cw["targets"]["gen9"]["ok"],
                             "gen9_vs_legacy_max_vertex_diff_m": cw.get("gen9_vs_legacy_max_vertex_diff_m"),
                             "report_modified": _mtime(CW_REPORT)}
    return out


def report_section(section: str, max_chars: int = 40_000) -> dict[str, Any]:
    rep = _load(QA_REPORT)
    if section not in rep:
        return {"error": f"unknown section; have {list(rep)}"}
    s = json.dumps(rep[section], indent=1)
    return {"section": section, "json": s[:max_chars], "truncated": len(s) > max_chars}


def probes(status: str | None = None, landmass: str | None = None) -> dict[str, Any]:
    rep = _load(QA_REPORT)
    ps = rep.get("probes", [])
    if status:
        ps = [p for p in ps if str(p.get("status", "")).upper().startswith(status.upper())]
    if landmass:
        ps = [p for p in ps if p.get("landmass") == landmass]
    return {"count": len(ps), "probes": ps}


def anomalies(cls: str | None = None, status: str | None = None, landmass: str | None = None, limit: int = 40,
              offset: int = 0, near_xy: list[float] | None = None, radius_m: float = 300.0) -> dict[str, Any]:
    """Anomaly clusters, worst first (score = multiple of the class threshold, then severity).
    status: COMPILER_FAILURE or REAL_GEOLOGY (prefix match)."""
    rep = _load(QA_REPORT)
    an = rep.get("anomalies", [])
    if cls:
        an = [a for a in an if a["class"].upper() == cls.upper()]
    if status:
        an = [a for a in an if a["status"].upper().startswith(status.upper())]
    if landmass:
        an = [a for a in an if a.get("landmass") == landmass]
    if near_xy:
        x, y = near_xy
        an = [a for a in an if math.hypot(a["worst_xy"][0] - x, a["worst_xy"][1] - y) <= radius_m]
    an = sorted(an, key=lambda a: (-float(a.get("score", 0)), -float(a.get("severity", 0))))
    limit = max(1, min(int(limit), 300))
    by = {}
    for a in an:
        by.setdefault(a["class"], {"COMPILER_FAILURE": 0, "REAL_GEOLOGY": 0})
        by[a["class"]][a["status"]] = by[a["class"]].get(a["status"], 0) + 1
    return {"total_matching": len(an), "by_class": by, "offset": offset, "anomalies": an[offset:offset + limit]}


def anomaly(anom_id: str) -> dict[str, Any]:
    rep = _load(QA_REPORT)
    for a in rep.get("anomalies", []):
        if a["id"] == anom_id:
            near = [p["id"] for p in rep.get("probes", []) if anom_id in (p.get("anomalies") or [])]
            return {**a, "threshold": rep["thresholds"].get(a["class"]), "probes_hit": near}
    raise KeyError(f"no anomaly {anom_id}")


# ================================================================================================ iteration log
def iteration_log(last: int | None = None) -> dict[str, Any]:
    log = json.loads(ITER_LOG.read_text(encoding="utf-8")) if ITER_LOG.is_file() else []
    items = log[-int(last):] if last else log
    return {"path": str(ITER_LOG), "iterations": len(log), "entries": items}


def iteration_log_append(title: str, findings: list[str], fixes: list[str], regression: str | None = None,
                         remaining: str | None = None, scorecard_override: dict[str, str] | None = None) -> dict[str, Any]:
    """Append the next iteration. Its scorecard is read from the CURRENT QA report (same 'nF/mG' format as the
    existing entries) so the log always matches what the build measured."""
    if not title or not isinstance(findings, list) or not isinstance(fixes, list) or not findings or not fixes:
        raise ValueError("title, findings (list) and fixes (list) are all required")
    log = json.loads(ITER_LOG.read_text(encoding="utf-8")) if ITER_LOG.is_file() else []
    rep = _load(QA_REPORT)
    entry: dict[str, Any] = {"iteration": (max((e.get("iteration", 0) for e in log), default=0) + 1), "title": title,
                             "findings": findings, "fixes": fixes,
                             "scorecard": scorecard_override or _fmt_scorecard(rep)}
    if regression:
        entry["regression"] = regression
    if remaining:
        entry["remaining"] = remaining
    entry["logged_by"] = "map-mcp"
    entry["qa_report_modified"] = _mtime(QA_REPORT)
    if ITER_LOG.is_file():
        ensure_dirs()
        bak = BACKUPS / time.strftime("%Y%m%d-%H%M%S") / ITER_LOG.name
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ITER_LOG, bak)
    log.append(entry)
    tmp = ITER_LOG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(log, indent=1), encoding="utf-8")
    tmp.replace(ITER_LOG)
    return {"appended": entry, "iterations": len(log)}


# ================================================================================================ waterfront
def waterfront_plan(section: str | None = None, offset: int = 0, limit: int = 50,
                    include_geometry: bool = False) -> dict[str, Any]:
    """Summary (km by edge type, rules, ring road, features, pier counts) or one list section paged:
    section in runs | piers | gates."""
    w = _load(WATERFRONT_PLAN)
    if not section:
        piers = w.get("piers", [])
        by = {}
        for p in piers:
            k = f"{p.get('source')}/{p.get('type')}"
            by[k] = by.get(k, 0) + 1
        runs = w.get("runs", [])
        return {"path": str(WATERFRONT_PLAN), "modified": _mtime(WATERFRONT_PLAN), "km_by_type": w.get("km_by_type"),
                "rules": w.get("rules"), "ring_road": w.get("roads"), "features": w.get("features"),
                "runs": len(runs), "runs_by_type": {t: sum(1 for r in runs if r.get("type") == t)
                                                   for t in sorted({r.get("type") for r in runs})},
                "piers": len(piers), "piers_by_source_type": by, "gates": len(w.get("gates", []))}
    items = w.get(section)
    if not isinstance(items, list):
        return {"error": f"section must be one of runs | piers | gates (have {list(w)})"}
    limit = max(1, min(int(limit), 200))
    page = items[offset:offset + limit]
    if not include_geometry:
        page = [{k: v for k, v in it.items() if k != "geometry"} for it in page]
    return {"section": section, "total": len(items), "offset": offset, "items": page}


# ================================================================================================ grid probe
MASTER_FIELDS = ("Z", "Zsrc", "owner", "d_in", "d_out", "corridor", "road_id", "B", "wall", "force", "wf_surface")
FIELD_DOC = {
    "Z": "master height (m, after every compiler pass)", "Zsrc": "owner piece's cleaned real DEM (no seam/coast/road edits)",
    "Zm": "COMPILED mesh height re-rasterised from the CodeWalker dump (QA input)", "slope": "QA slope of Zm (deg)",
    "owner": "piece id (0 = water, >0 = land piece)", "d_in": "distance inland from the coast edge (m)",
    "d_out": "distance offshore (m)", "corridor": "graded road core class (0 none)", "road_id": "graded road id + 1",
    "B": "natural-beach weight 0..1", "wall": "retaining-wall core", "force": "breakline: full-res mesh node",
    "wf_surface": "0 terrain, 1 stone pavers (esplanade walk), 2 concrete (port apron / outline pier deck)",
    "v_<CLASS>": "QA violation mask of that class (e.g. v_SEAM_STEP)",
}


_MASTER_CACHE: dict[str, tuple[float, Any]] = {}


def clear_master_cache() -> None:
    """Close and release all cached master mmaps so Windows builds can overwrite MASTER/*.npy cleanly."""
    for _, arr in list(_MASTER_CACHE.values()):
        mm = getattr(arr, "_mmap", None)
        if mm is not None:
            try:
                mm.close()
            except Exception:  # noqa: BLE001
                pass
    _MASTER_CACHE.clear()


def _master(name: str):
    p = MASTER / f"{name}.npy"
    if not p.is_file():
        raise FileNotFoundError(f"no master field {name} ({p})")
    mt = p.stat().st_mtime
    hit = _MASTER_CACHE.get(name)
    if hit is not None and hit[0] == mt:
        return hit[1]
    if hit is not None:
        mm = getattr(hit[1], "_mmap", None)
        if mm is not None:
            try:
                mm.close()
            except Exception:  # noqa: BLE001
                pass
    arr = np.load(p, mmap_mode="r")
    _MASTER_CACHE[name] = (mt, arr)
    return arr


_QA_CACHE: dict[str, Any] = {}


def _qa_field(name: str):
    """Zm / slope / v_<CLASS> from qa_fields.npz (compressed: decompressed once per server, re-read when it changes)."""
    mt = QA_FIELDS.stat().st_mtime
    key = (name, mt)
    if key not in _QA_CACHE:
        for k in [k for k in _QA_CACHE if k[0] == name]:
            del _QA_CACHE[k]
        with np.load(QA_FIELDS) as z:
            if name not in z.files:
                raise KeyError(f"{name} not in qa_fields.npz ({z.files})")
            _QA_CACHE[key] = z[name]
    return _QA_CACHE[key]


def field(name: str):
    if name in ("Zm", "slope") or name.startswith("v_"):
        return _qa_field(name)
    return _master(name)


def corridor_classes() -> dict[int, str]:
    try:
        from src.gis import phase1_terrain_compiler as C
        return {i + 1: c for i, c in enumerate(C.ROAD_CLASSES)}
    except Exception:  # noqa: BLE001
        return {1: "coastal_ring", 2: "seam_arterial", 3: "expressway", 4: "arterial", 5: "ramp"}


def grid_probe(x: float, y: float, radius: int = 6, step: int = 1,
               fields: list[str] | None = None) -> dict[str, Any]:
    """Window of master-grid values around layout (x, y). Rows are printed NORTH FIRST (top = +y), columns west->east.
    Window is (2*radius+1)^2 samples spaced `step` m (radius <= 20)."""
    G = _G()
    fields = fields or ["Z", "Zsrc", "owner", "d_in", "corridor"]
    radius = max(0, min(int(radius), 20))
    step = max(1, min(int(step), 64))
    r0, c0 = int(round(y - G.Y0)), int(round(x - G.X0))
    if not (0 <= r0 < G.NY and 0 <= c0 < G.NX):
        raise ValueError(f"({x}, {y}) is outside the grid x [{G.X0}, {G.X0 + G.NX - 1}], y [{G.Y0}, {G.Y0 + G.NY - 1}]")
    rows = [r for r in range(r0 + radius * step, r0 - radius * step - 1, -step) if 0 <= r < G.NY]
    cols = [c for c in range(c0 - radius * step, c0 + radius * step + 1, step) if 0 <= c < G.NX]
    out: dict[str, Any] = {"center_xy": [G.X0 + c0, G.Y0 + r0], "step_m": step,
                           "x_cols": [G.X0 + c for c in cols], "y_rows_north_first": [G.Y0 + r for r in rows],
                           "fields": {}, "at_center": {}, "field_doc": {}}
    for f in fields:
        a = field(f)
        win = np.asarray(a[np.ix_(rows, cols)])
        isf = np.issubdtype(win.dtype, np.floating)
        vals = np.round(win.astype(np.float64), 2).tolist() if isf else win.astype(np.int64).tolist()
        out["fields"][f] = vals
        cv = a[r0, c0]
        out["at_center"][f] = round(float(cv), 3) if isf else int(cv)
        stats_win = np.asarray(a[max(0, r0 - radius * step):r0 + radius * step + 1,
                                 max(0, c0 - radius * step):c0 + radius * step + 1]).astype(np.float64)
        out.setdefault("window_stats", {})[f] = {"min": round(float(stats_win.min()), 3),
                                                 "max": round(float(stats_win.max()), 3),
                                                 "mean": round(float(stats_win.mean()), 3)}
        out["field_doc"][f] = FIELD_DOC.get(f) or FIELD_DOC["v_<CLASS>"]
    if "Z" in fields and "Zsrc" in fields:
        out["at_center"]["Z_minus_Zsrc"] = round(out["at_center"]["Z"] - out["at_center"]["Zsrc"], 3)
    if "corridor" in fields:
        out["corridor_classes"] = corridor_classes()
    return out


def available_fields() -> dict[str, Any]:
    have = sorted(p.stem for p in MASTER.glob("*.npy"))
    qa = []
    if QA_FIELDS.is_file():
        import zipfile
        with zipfile.ZipFile(QA_FIELDS) as z:
            qa = [n[:-4] for n in z.namelist()]
    return {"master": have, "qa_fields": qa, "doc": FIELD_DOC}


# ================================================================================================ crop render
@lru_cache(maxsize=2)
def _pickle(path: str, mtime: float):
    with open(path, "rb") as f:
        return pickle.load(f)   # our own build output (trusted), never user-supplied paths


def _wf():
    p = MASTER / "waterfront.pkl"
    return _pickle(str(p), p.stat().st_mtime) if p.is_file() else None


def _lines():
    p = MASTER / "lines.pkl"
    return _pickle(str(p), p.stat().st_mtime) if p.is_file() else None


def _font(size: int):
    from PIL import ImageFont
    for f in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


ROAD_COL = {"coastal_ring": (250, 230, 80), "expressway": (255, 150, 60), "seam_arterial": (120, 230, 255),
            "arterial": (210, 210, 210), "ramp": (190, 170, 255)}
EDGE_COL = {"esplanade": (60, 140, 255), "port": (255, 110, 30), "beach": (255, 215, 0)}
ALL_OVERLAYS = ("edges", "piers", "roads", "features", "anomalies", "probes", "sectors", "seams", "walls", "scale")


def crop_render(x0: float, y0: float, x1: float, y1: float, base: str = "Z", overlays: list[str] | None = None,
                max_px: int = 1400, anomaly_class: str | None = None) -> dict[str, Any]:
    """Hillshade of any layout XY box (m) with the waterfront plan, roads and QA marks drawn on top.
    base: Z (master) | Zsrc (real cleaned DEM) | Zm (compiled mesh) | diff (Z - Zsrc, blue = lowered, red = raised,
    +-10 m) | slope (deg of the chosen surface, 0-45) | slope_Zm.
    Returns {'png': bytes, 'path': saved copy, 'legend': str, ...}."""
    from PIL import Image, ImageDraw

    from src.gis.phase1_terrain_atlas import hillshade

    G = _G()
    overlays = list(ALL_OVERLAYS) if overlays is None else [o.strip() for o in overlays]
    xa, xb = sorted((float(x0), float(x1)))
    ya, yb = sorted((float(y0), float(y1)))
    xa, ya = max(xa, G.X0), max(ya, G.Y0)
    xb, yb = min(xb, G.X0 + G.NX - 1), min(yb, G.Y0 + G.NY - 1)
    if xb - xa < 8 or yb - ya < 8:
        raise ValueError("box must be at least 8 m on each side and inside the grid")
    if max(xb - xa, yb - ya) > 6000:
        raise ValueError("box larger than 6 km; use the atlas maps (map_hillshade.png etc.) for the whole city")
    max_px = max(200, min(int(max_px), 2000))
    ext = max(xb - xa, yb - ya)
    s = max(1, math.ceil(ext / max_px))                       # metres per raster sample
    rs = slice(int(ya - G.Y0), int(yb - G.Y0) + 1, s)
    cs = slice(int(xa - G.X0), int(xb - G.X0) + 1, s)
    owner = np.asarray(field("owner")[rs, cs])
    land = owner > 0
    surf_name = {"Zsrc": "Zsrc", "Zm": "Zm", "slope_Zm": "Zm"}.get(base, "Z")
    Z = np.asarray(field(surf_name)[rs, cs], np.float32)
    hs = hillshade(Z, s)
    if base == "diff":
        d = np.asarray(field("Z")[rs, cs], np.float32) - np.asarray(field("Zsrc")[rs, cs], np.float32)
        t = np.clip(d / 10.0, -1, 1)
        rgb = np.stack([0.5 + 0.5 * np.clip(t, 0, 1) - 0.3 * np.clip(-t, 0, 1),
                        0.5 - 0.35 * np.abs(t), 0.5 + 0.5 * np.clip(-t, 0, 1) - 0.3 * np.clip(t, 0, 1)], -1)
        rgb = rgb * (0.55 + 0.45 * hs[..., None])
        rgb = np.where(land[..., None], rgb, np.array([0.15, 0.2, 0.28]))
    elif base in ("slope", "slope_Zm"):
        gy, gx = np.gradient(Z, s)
        sl = np.degrees(np.arctan(np.hypot(gx, gy)))
        t = np.clip(sl / 45.0, 0, 1)
        rgb = np.stack([np.clip(2 * t, 0, 1), np.clip(2 - 2 * t, 0, 1) * np.clip(2 * t, 0.3, 1), 0.15 * (1 - t)], -1)
        rgb = np.where(land[..., None], rgb * (0.55 + 0.45 * hs[..., None]), np.array([0.12, 0.16, 0.22]))
    else:
        zt = np.clip(Z / 60.0, 0, 1)
        landc = np.stack([0.55 + 0.35 * zt, 0.62 + 0.15 * zt, 0.42 + 0.25 * zt], -1) * (0.35 + 0.65 * hs[..., None])
        wat = np.stack([np.full_like(zt, 0.22), np.full_like(zt, 0.33), np.full_like(zt, 0.48)], -1) \
            * (0.75 + 0.25 * np.clip((Z + 12) / 12, 0, 1))[..., None]
        rgb = np.where(land[..., None], landc, wat)
        try:
            sf = np.asarray(field("wf_surface")[rs, cs])
            rgb = np.where((sf == 1)[..., None], rgb * np.array([1.0, 0.95, 0.85]) * 1.05, rgb)
            rgb = np.where((sf == 2)[..., None], rgb * 0.8 + 0.12, rgb)
        except FileNotFoundError:
            pass
    im = Image.fromarray((np.clip(rgb, 0, 1)[::-1] * 255).astype(np.uint8))
    up = max(1, min(8, int(max_px // max(im.width, im.height))))
    if up > 1:
        im = im.resize((im.width * up, im.height * up), Image.BILINEAR)
    k = up / s                                                  # pixels per metre
    H = im.height
    xo, yo = G.X0 + cs.start, G.Y0 + rs.start

    def tf(x, y):
        return ((x - xo) * k, H - 1 - (y - yo) * k)

    def in_box(x, y, pad=0.0):
        return xa - pad <= x <= xb + pad and ya - pad <= y <= yb + pad

    from shapely.geometry import box as sbox
    clip = sbox(xa - 50, ya - 50, xb + 50, yb + 50)
    d = ImageDraw.Draw(im)
    lw = max(1, int(round(k * 1.0)))
    f_s = _font(max(11, min(16, int(6 + k * 3))))
    legend = [f"box x [{xa:.0f}, {xb:.0f}] y [{ya:.0f}, {yb:.0f}] m, {k:.2f} px/m, base={base}"]
    lines = _lines()
    if "sectors" in overlays:
        for i in range(G.TI[0], G.TI[-1] + 2):
            if xa <= i * G.TILE <= xb:
                d.line([tf(i * G.TILE, ya), tf(i * G.TILE, yb)], fill=(255, 255, 255), width=1)
        for j in range(G.TJ[0], G.TJ[-1] + 2):
            if ya <= j * G.TILE <= yb:
                d.line([tf(xa, j * G.TILE), tf(xb, j * G.TILE)], fill=(255, 255, 255), width=1)
        legend.append("thin white: 512 m sector borders")
    if lines and "seams" in overlays:
        for g in lines.get("adjacency", {}).values():
            g = g.intersection(clip)
            for gg in getattr(g, "geoms", [g]):
                if gg.is_empty or not hasattr(gg, "coords"):
                    continue
                d.line([tf(*p) for p in gg.coords], fill=(255, 70, 110), width=max(1, lw))
        legend.append("rose thin: piece seam lines (blend bands straddle them)")
    if lines and "walls" in overlays:
        for g in lines.get("walls", []):
            g = (g[1] if isinstance(g, tuple) else g).intersection(clip)
            for gg in getattr(g, "geoms", [g]):
                if gg.is_empty or not hasattr(gg, "coords"):
                    continue
                d.line([tf(*p) for p in gg.coords], fill=(30, 30, 30), width=max(2, lw * 2))
        legend.append("black: retaining walls")
    if lines and "roads" in overlays:
        for c, g in lines.get("roads", []):
            g = g.intersection(clip)
            for gg in getattr(g, "geoms", [g]):
                if gg.is_empty or not hasattr(gg, "coords"):
                    continue
                d.line([tf(*p) for p in gg.coords], fill=ROAD_COL.get(c, (200, 200, 200)),
                       width=max(1, int(round(2.0 * k))))
        legend.append("roads (centrelines): yellow coastal ring, orange expressway, cyan seam arterial, "
                      "grey arterial, lilac ramp")
    wf = _wf()
    if wf is not None:
        plan, feats = wf["plan"], wf["features"]
        if "piers" in overlays:
            layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
            dl = ImageDraw.Draw(layer)
            for p in plan["piers"]:
                for gg in getattr(p["geom"], "geoms", [p["geom"]]):
                    if not gg.intersects(clip):
                        continue
                    col = (150, 80, 255) if p["source"] == "osm_transplant" else (255, 0, 220)
                    dl.polygon([tf(*q) for q in gg.exterior.coords], fill=col + (95,), outline=col + (255,))
            im = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
            d = ImageDraw.Draw(im)
            legend.append("piers (translucent): magenta = real outline fingers / OSM / POI, violet = transplanted real "
                          "OSM footprints")
        if "edges" in overlays:
            r = max(2.0, 2.5 * k)
            for sg in plan["segments"]:
                x, y = sg["xy"]
                if in_box(x, y, 30):
                    px, py = tf(x, y)
                    d.ellipse([px - r, py - r, px + r, py + r], fill=EDGE_COL.get(sg["type"], (255, 255, 255)))
            legend.append("coast edge type every 25 m: blue esplanade, orange port, yellow beach")
        if "features" in overlays:
            for g in feats.get("railings", []):
                if g.intersects(clip):
                    d.line([tf(*p) for p in g.coords], fill=(255, 255, 255), width=lw)
            for g in feats.get("fences", []):
                if g.intersects(clip):
                    d.line([tf(*p) for p in g.coords], fill=(230, 30, 30), width=lw)
            for gt in feats.get("gates", []):
                x, y = gt["xy"]
                if in_box(x, y):
                    px, py = tf(x, y)
                    rr = max(3.0, 4 * k)
                    d.rectangle([px - rr, py - rr, px + rr, py + rr], outline=(40, 230, 60), width=2)
            if k >= 0.5:
                for x, y in feats.get("trees", []):
                    if in_box(x, y):
                        px, py = tf(x, y)
                        rr = max(1.5, 3 * k)
                        d.ellipse([px - rr, py - rr, px + rr, py + rr], fill=(30, 110, 40))
            legend.append("white: seawall railing, red: port fence, green squares: gates, dark green: trees")
    if "anomalies" in overlays or "probes" in overlays:
        try:
            rep = _load(QA_REPORT)
        except FileNotFoundError:
            rep = {}
        if "anomalies" in overlays:
            for a in rep.get("anomalies", []):
                if anomaly_class and a["class"] != anomaly_class:
                    continue
                bx0, by0, bx1, by1 = a["bbox"]
                if bx1 < xa or bx0 > xb or by1 < ya or by0 > yb:
                    continue
                col = (230, 20, 30) if a["status"] == "COMPILER_FAILURE" else (245, 150, 0)
                p0, p1 = tf(bx0, by1), tf(bx1, by0)
                d.rectangle([p0, p1], outline=col, width=2)
                wx, wy = tf(*a["worst_xy"])
                d.ellipse([wx - 4, wy - 4, wx + 4, wy + 4], outline=col, width=2)
                d.text((p0[0] + 3, p0[1] + 2), f"{a['id']} {a['class']}", fill=col, font=f_s)
            legend.append("QA boxes: red = COMPILER_FAILURE, amber = REAL_GEOLOGY, circle = worst node")
        if "probes" in overlays:
            for p in rep.get("probes", []):
                x, y = p["xy"]
                if in_box(x, y):
                    px, py = tf(x, y)
                    col = (0, 120, 255) if str(p["status"]).startswith("PASS") else (220, 0, 200)
                    d.rectangle([px - 6, py - 6, px + 6, py + 6], outline=col, width=2)
                    d.text((px + 8, py - 8), p["id"], fill=col, font=f_s)
            legend.append("squares: probes (blue pass, magenta fail)")
    if "scale" in overlays:
        e10 = 10 ** math.floor(math.log10(max(ext / 4, 1)))
        bar = max(m * e10 for m in (1, 2, 5) if m * e10 <= max(ext / 4, 1))
        bx, by = 12, H - 16
        d.rectangle([bx - 4, by - 18, bx + bar * k + 60, by + 8], fill=(0, 0, 0))
        d.line([(bx, by), (bx + bar * k, by)], fill=(255, 255, 255), width=3)
        d.text((bx + bar * k + 6, by - 14), f"{bar:.0f} m", fill=(255, 255, 255), font=f_s)
        d.text((bx, by - 16), "N up", fill=(255, 255, 255), font=f_s)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    png = buf.getvalue()
    ensure_dirs()
    fp = RENDERS / f"crop_{base}_{int(xa)}_{int(ya)}_{int(xb)}_{int(yb)}.png"
    fp.write_bytes(png)
    return {"png": png, "path": str(fp), "size_px": [im.width, im.height], "px_per_m": round(k, 3),
            "legend": "\n".join(legend)}
