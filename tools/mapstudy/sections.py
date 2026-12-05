"""Cross-section drawings of studied map pieces: cut each mesh across its long axis and plot the profile.

    python -B tools/mapstudy/sections.py <study dir> [name ...]  ->  <study dir>/sections/<name>.png + sheet.png

The long axis comes from the principal direction of the vertices in plan view; three cuts (25/50/75 %) are drawn
in metres with a 0.25 m grid so slab depths, parapet sizes, kerb steps and copings can be read off directly.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_study import parse_geometry  # noqa: E402
import xml.etree.ElementTree as ET  # noqa: E402

COLS = [(200, 40, 40), (40, 120, 200), (40, 160, 60)]


def load(path):
    root = ET.parse(path).getroot()
    Vs, Ts, off = [], [], 0
    for g in root.findall("./DrawableModelsHigh/Item/Geometries/Item"):
        _l, cols, idx = parse_geometry(g)
        Vs.append(cols["Position"])
        Ts.append(idx + off)
        off += len(cols["Position"])
    return np.concatenate(Vs), np.concatenate(Ts)


def cut(V, T, origin, normal):
    d = (V - origin) @ normal
    P, D = V[T], d[T]
    segs = []
    for tri, dd in zip(P, D):
        s = np.sign(dd)
        if s.min() >= 0 or s.max() <= 0:
            continue
        pts = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if (dd[i] < 0) != (dd[j] < 0):
                t = dd[i] / (dd[i] - dd[j])
                pts.append(tri[i] + t * (tri[j] - tri[i]))
        if len(pts) == 2:
            segs.append(pts)
    return np.array(segs)


def draw(name, V, T, out, size=900):
    xy = V[:, :2] - V[:, :2].mean(0)
    w, vec = np.linalg.eigh(np.cov(xy.T))
    long = vec[:, np.argmax(w)]
    across = np.array([-long[1], long[0]])
    proj = xy @ long
    lo, hi = proj.min(), proj.max()
    secs = []
    for f in (0.25, 0.5, 0.75):
        o = np.r_[V[:, :2].mean(0) + long * (lo + f * (hi - lo)), 0.0]
        s = cut(V, T, o, np.r_[long, 0.0])
        if len(s):
            u = (s[:, :, :2] - o[:2]) @ across
            secs.append(np.stack([u, s[:, :, 2]], -1))
    img = Image.new("RGB", (size, size), "white")
    dr = ImageDraw.Draw(img)
    if not secs:
        dr.text((10, 10), name + ": no section", fill="black")
        img.save(out)
        return img
    allp = np.concatenate([s.reshape(-1, 2) for s in secs])
    c = (allp.max(0) + allp.min(0)) / 2
    span = max(np.ptp(allp[:, 0]), np.ptp(allp[:, 1]), 1.0) * 1.08
    sc = size / span

    def px(p):
        return ((p[0] - c[0]) * sc + size / 2, size / 2 - (p[1] - c[1]) * sc)

    grid = 0.25 if span < 12 else (1.0 if span < 60 else 5.0)
    for g in np.arange(np.floor((c[0] - span / 2) / grid) * grid, c[0] + span / 2, grid):
        x = px((g, 0))[0]
        dr.line([(x, 0), (x, size)], fill=(235, 235, 235) if round(g / grid) % 4 else (200, 200, 200))
    for g in np.arange(np.floor((c[1] - span / 2) / grid) * grid, c[1] + span / 2, grid):
        y = px((0, g))[1]
        dr.line([(0, y), (size, y)], fill=(235, 235, 235) if round(g / grid) % 4 else (200, 200, 200))
    for k, s in enumerate(secs):
        for a, b in s:
            dr.line([px(a), px(b)], fill=COLS[k], width=2)
    dr.text((8, 8), f"{name}  grid {grid:g} m (bold every {4 * grid:g} m)  cuts at 25/50/75% of long axis", fill="black")
    img.save(out)
    return img


def main(study, names):
    study = Path(study)
    (study / "sections").mkdir(exist_ok=True)
    files = [study / "xml" / f"{n}.xml" for n in names] if names else sorted((study / "xml").glob("*.xml"))
    thumbs = []
    for f in files:
        try:
            V, T = load(f)
            im = draw(f.stem, V, T, study / "sections" / f"{f.stem}.png")
            thumbs.append(im.resize((450, 450)))
            print("section", f.stem)
        except Exception as e:
            print("skip", f.stem, repr(e))
    cols = 4
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 450, rows * 450), "white")
    for i, t in enumerate(thumbs):
        sheet.paste(t, ((i % cols) * 450, (i // cols) * 450))
    sheet.save(study / "sections" / "sheet.png")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
