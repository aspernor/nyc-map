"""Measure how vanilla GTA V map pieces are built, from mapstudy's CodeWalker XML dumps.

    python -B tools/mapstudy/analyze_study.py <study dir>   ->  <study dir>/measurements.json + summary on stdout

Per drawable: shaders (file, bucket, textures, tiling params), per-geometry vertex layout/counts, vertex-colour use,
texel density (metres per UV unit), and solid-thickness distributions measured by casting parallel rays along X, Y
and Z through the mesh (entry on a front face, exit on the next back face). Also: share of chamfer faces (normals
20-70 deg off vertical), the step heights of near-vertical faces (kerbs, parapets) and LOD levels present.
Reads only our own local dumps; nothing from the game is copied into the repo.
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

COMP = {"Position": 3, "Normal": 3, "Colour0": 4, "Colour1": 4, "Tangent": 4, "BlendWeights": 4, "BlendIndices": 4}


def comp_count(tag):
    if tag in COMP:
        return COMP[tag]
    if tag.startswith("TexCoord"):
        return 2
    return None


def parse_geometry(g):
    vb = g.find("./VertexBuffer")
    layout = [c.tag for c in vb.find("Layout")]
    data = vb.find("Data")
    if data is None:
        data = vb.find("Data2")
    rows = [r.split() for r in data.text.strip().splitlines() if r.strip()]
    n = len(rows[0])
    counts = [comp_count(t) for t in layout]
    if None in counts or sum(counts) != n:      # unknown component: infer the gap from the row width
        known = sum(c for c in counts if c)
        miss = [i for i, c in enumerate(counts) if c is None]
        if len(miss) == 1:
            counts[miss[0]] = n - known
    arr = np.array(rows, dtype=float)
    cols, o = {}, 0
    for t, c in zip(layout, counts):
        cols[t] = arr[:, o:o + c]
        o += c
    idx = np.array(g.find("./IndexBuffer/Data").text.split(), dtype=np.int64).reshape(-1, 3)
    return layout, cols, idx


def shader_table(root):
    out = []
    for s in root.findall("./ShaderGroup/Shaders/Item"):
        params, tex = {}, {}
        for p in s.findall("./Parameters/Item"):
            if p.get("type") == "Texture":
                nm = p.find("Name")
                tex[p.get("name")] = nm.text if nm is not None else None
            elif p.get("type") == "Vector":
                params[p.get("name")] = [float(p.get(k, 0)) for k in "xyzw"]
            elif p.get("type") == "Array":
                params[p.get("name")] = "array"
        out.append({"name": (s.findtext("Name") or ""), "file": s.findtext("FileName"),
                    "bucket": s.findtext("RenderBucket"), "textures": tex, "params": params})
    return out


def ray_thickness(V, T, axis, step):
    """Solid runs along `axis`: rays on a grid in the other two axes, sorted hits, pair entry(front)->exit(back)."""
    a, b = [i for i in range(3) if i != axis]
    P = V[T]                                          # (n,3,3)
    e1, e2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    nrm = np.cross(e1, e2)
    keep = np.abs(nrm[:, axis]) > 1e-9
    P, nrm = P[keep], nrm[keep]
    lo = V[:, [a, b]].min(0)
    hits = {}
    for tri, nn in zip(P, nrm):
        pa, pb = tri[:, a], tri[:, b]
        ia0, ia1 = int(np.ceil((pa.min() - lo[0]) / step)), int(np.floor((pa.max() - lo[0]) / step))
        ib0, ib1 = int(np.ceil((pb.min() - lo[1]) / step)), int(np.floor((pb.max() - lo[1]) / step))
        if ia1 < ia0 or ib1 < ib0:
            continue
        ga, gb = np.meshgrid(lo[0] + step * np.arange(ia0, ia1 + 1), lo[1] + step * np.arange(ib0, ib1 + 1))
        ga, gb = ga.ravel(), gb.ravel()
        x0, y0 = pa[0], pb[0]
        d = (pa[1] - x0) * (pb[2] - y0) - (pa[2] - x0) * (pb[1] - y0)
        if abs(d) < 1e-12:
            continue
        u = ((ga - x0) * (pb[2] - y0) - (pa[2] - x0) * (gb - y0)) / d
        v = ((pa[1] - x0) * (gb - y0) - (ga - x0) * (pb[1] - y0)) / d
        m = (u >= 0) & (v >= 0) & (u + v <= 1)
        if not m.any():
            continue
        z = tri[0, axis] + u[m] * (tri[1, axis] - tri[0, axis]) + v[m] * (tri[2, axis] - tri[0, axis])
        sgn = 1 if nn[axis] > 0 else -1               # +: faces +axis (exit going +), -: faces -axis (entry going +)
        for k, zz in zip(zip(np.round(ga[m] / step).astype(int), np.round(gb[m] / step).astype(int)), z):
            hits.setdefault(k, []).append((zz, sgn))
    runs = []
    for lst in hits.values():
        lst.sort()
        open_at = None
        for z, s in lst:
            if s < 0 and open_at is None:
                open_at = z
            elif s > 0 and open_at is not None:
                if z - open_at > 0.01:
                    runs.append(z - open_at)
                open_at = None
    return np.array(runs)


def dist(x):
    if len(x) == 0:
        return None
    q = np.percentile(x, [10, 50, 90])
    hist, edges = np.histogram(x, bins=[0, .05, .1, .15, .2, .3, .5, .75, 1, 1.5, 2, 3, 5, 10, 1e9])
    modes = sorted(zip(hist, edges[:-1], edges[1:]), reverse=True)[:3]
    return {"n": int(len(x)), "p10": round(float(q[0]), 3), "p50": round(float(q[1]), 3), "p90": round(float(q[2]), 3),
            "top_bins": [[f"{lo:g}-{hi:g}", int(c)] for c, lo, hi in modes if c]}


def analyse(path):
    root = ET.parse(path).getroot()
    rec = {"shaders": shader_table(root), "lods": {}}
    for lod in ("DrawableModelsHigh", "DrawableModelsMedium", "DrawableModelsLow", "DrawableModelsVeryLow"):
        items = root.findall(f"./{lod}/Item/Geometries/Item")
        if items:
            rec["lods"][lod] = len(items)
    allV, allT, geos, off = [], [], [], 0
    for g in root.findall("./DrawableModelsHigh/Item/Geometries/Item"):
        layout, cols, idx = parse_geometry(g)
        V = cols["Position"]
        si = int(g.findtext("ShaderIndex") or g.find("ShaderIndex").get("value", 0)) if g.find("ShaderIndex") is not None else 0
        P = V[idx]
        area = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        info = {"shader": si, "layout": layout, "verts": len(V), "tris": len(idx), "area_m2": round(float(area.sum()), 1)}
        if "TexCoord0" in cols:
            uv = cols["TexCoord0"][idx]
            el = np.linalg.norm(P[:, 1] - P[:, 0], axis=1)
            ul = np.linalg.norm(uv[:, 1] - uv[:, 0], axis=1)
            ok = (el > 0.05) & (ul > 1e-5)
            if ok.any():
                info["m_per_uv"] = round(float(np.median(el[ok] / ul[ok])), 3)
        for c in ("Colour0", "Colour1"):
            if c in cols:
                col = cols[c]
                info[c] = {"min": np.round(col.min(0), 0).tolist(), "max": np.round(col.max(0), 0).tolist(),
                           "mean": np.round(col.mean(0), 1).tolist()}
        geos.append(info)
        allV.append(V)
        allT.append(idx + off)
        off += len(V)
    rec["geometries"] = geos
    if not allV:
        return rec
    V, T = np.concatenate(allV), np.concatenate(allT)
    rec["bbox"] = [np.round(V.min(0), 2).tolist(), np.round(V.max(0), 2).tolist()]
    rec["tris"], rec["verts"] = int(len(T)), int(len(V))
    P = V[T]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    a = 0.5 * np.linalg.norm(n, axis=1)
    nz = np.abs(n[:, 2]) / np.maximum(2 * a, 1e-12)
    ang = np.degrees(np.arccos(np.clip(nz, 0, 1)))
    rec["area_share"] = {"horizontal(<20deg)": round(float(a[ang < 20].sum() / a.sum()), 3),
                         "chamfer(20-70)": round(float(a[(ang >= 20) & (ang <= 70)].sum() / a.sum()), 3),
                         "vertical(>70)": round(float(a[ang > 70].sum() / a.sum()), 3)}
    vert = ang > 80
    if vert.any():
        h = P[vert][:, :, 2].max(1) - P[vert][:, :, 2].min(1)
        rec["vertical_face_heights"] = dist(h[h > 0.02])
    ext = V.max(0) - V.min(0)
    step = float(np.clip(max(ext[0], ext[1]) / 150.0, 0.1, 1.0))
    rec["ray_step"] = step
    rec["thickness"] = {ax: dist(ray_thickness(V, T, i, step)) for i, ax in enumerate("xyz")}
    return rec


def main(study):
    study = Path(study)
    out = {}
    for x in sorted((study / "xml").glob("*.xml")):
        try:
            out[x.stem] = analyse(x)
        except Exception as e:                          # keep going: one odd file should not sink the survey
            out[x.stem] = {"error": repr(e)}
        r = out[x.stem]
        th = r.get("thickness", {})
        print(f"{x.stem:32s} tris {r.get('tris', 0):6d} bbox {r.get('bbox')} "
              f"z-thick {th.get('z') and th['z']['p50']} x {th.get('x') and th['x']['p50']} y {th.get('y') and th['y']['p50']} "
              f"shaders {[s['file'] for s in r.get('shaders', [])]}")
    (study / "measurements.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
