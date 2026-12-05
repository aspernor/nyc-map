"""Measure vanilla prop local axes from the exported .ydr/.yft geometry (propdump OBJ, GTA local space).

    python qa_shots/measure_prop_fronts.py prop_bench_01a prop_parkingpay ...   # -> JSON on stdout

Per archetype: model bbox (local X/Y/Z), long horizontal axis, pivot position along it (start / center /
end), and the area of outward-facing triangles per horizontal direction (+X, -X, +Y, -Y). The semantic
front of a directional prop is the side carrying the detail (screen, seat, valves, signal heads): the
direction with the most outward face area once the symmetric box faces cancel. Winding is calibrated on
`prop_bench_01a` (verified front -Y in prop_map's orientation block).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

EXTRACT_DIRS = [Path(r"D:\nyc-map-build\prop_sheets\audit\extract"), Path(r"D:\nyc-map-build\prop_sheets\extract")]


def load_obj(name: str) -> tuple[np.ndarray, np.ndarray]:
    for d in EXTRACT_DIRS:
        p = d / name / f"{name}.obj"
        if p.exists():
            break
    else:
        raise FileNotFoundError(name)
    vs, fs = [], []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("v "):
            vs.append([float(t) for t in line.split()[1:4]])
        elif line.startswith("f "):
            fs.append([int(t.split("/")[0]) - 1 for t in line.split()[1:4]])
    return np.asarray(vs, float), np.asarray(fs, int)


def measure(name: str, winding: float = 1.0) -> dict:
    v, f = load_obj(name)
    mn, mx = v.min(0), v.max(0)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a) * winding  # |n| = 2 * area
    area = 0.5 * np.linalg.norm(n, axis=1)
    unit = n / np.maximum(1e-12, np.linalg.norm(n, axis=1))[:, None]
    dirs = {"+X": (0, 1), "-X": (0, -1), "+Y": (1, 1), "-Y": (1, -1)}
    face = {}
    for k, (ax, sg) in dirs.items():
        comp = unit[:, ax] * sg
        face[k] = round(float((area * np.clip(comp, 0, None) * (comp > 0.5)).sum()), 3)
    ext = mx - mn
    long_ax = "X" if ext[0] >= ext[1] else "Y"
    i = 0 if long_ax == "X" else 1
    lo, hi = float(mn[i]), float(mx[i])
    L = hi - lo
    pivot = "start" if abs(lo) <= 0.12 * L else ("end" if abs(hi) <= 0.12 * L else ("center" if abs(lo + hi) <= 0.2 * L else "offset"))
    cen = (area[:, None] * (a + b + c) / 3.0).sum(0) / max(1e-9, area.sum())
    return {"name": name, "min": [round(x, 3) for x in mn], "max": [round(x, 3) for x in mx],
            "extent": [round(x, 3) for x in ext], "long_axis": long_ax, "pivot": pivot,
            "span": [round(lo, 3), round(hi, 3)], "face_area": face,
            "area_centroid": [round(float(x), 3) for x in cen]}


def main() -> None:
    cal = measure("prop_bench_01a")
    winding = 1.0 if cal["face_area"]["-Y"] >= cal["face_area"]["+Y"] else -1.0
    out = {"winding": winding, "props": [measure(n, winding) for n in sys.argv[1:]]}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
