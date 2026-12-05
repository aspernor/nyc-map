"""Orthographic axis views of exported vanilla props (propdump OBJ, GTA local space) for orientation work.

    python qa_shots/prop_axis_views.py OUT.jpg prop_a prop_b ...

Per prop three panels with labelled local axes: TOP (+X right, +Y up), FROM -Y (looking toward +Y; +X right,
+Z up) and FROM +X (looking toward -X; +Y right, +Z up). The pivot (local origin) is a red cross. Flat shading
by face normal, painter's order; no textures, so the shape alone tells which side carries the detail.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure_prop_fronts import load_obj  # noqa: E402
from prop_contact_sheet import font  # noqa: E402

PANEL = 300
VIEWS = {  # name: (screen-x axis, screen-y axis, depth axis (larger = nearer the viewer), sign of depth)
    "TOP": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "FROM -Y": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "FROM +X": ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
}
AXIS_LABELS = {"TOP": ("+X", "+Y"), "FROM -Y": ("+X", "+Z"), "FROM +X": ("+Y", "+Z")}


def render(name: str) -> Image.Image:
    v, f = load_obj(name)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a)
    nn = n / np.maximum(1e-12, np.linalg.norm(n, axis=1))[:, None]
    img = Image.new("RGB", (PANEL * 3, PANEL + 40), (30, 32, 36))
    d = ImageDraw.Draw(img)
    d.text((8, 6), name, font=font(20, True), fill=(255, 255, 255))
    mn, mx = v.min(0), v.max(0)
    for pi, (vname, (sx, sy, sd)) in enumerate(VIEWS.items()):
        S, Y, D = np.array(sx, float), np.array(sy, float), np.array(sd, float)
        span = max(float((mx - mn) @ np.abs(S)), float((mx - mn) @ np.abs(Y)), 0.3)
        scale = (PANEL - 40) / span
        cx = float(((mx + mn) / 2) @ S)
        cy = float(((mx + mn) / 2) @ Y)
        ox, oy = pi * PANEL + PANEL / 2, 40 + PANEL / 2

        def to_px(p):
            return ox + (p @ S - cx) * scale, oy - (p @ Y - cy) * scale

        depth = ((a + b + c) / 3.0) @ D
        light = np.abs(nn @ np.array([0.35, -0.55, 0.75]))
        for i in np.argsort(depth):
            shade = int(70 + 150 * light[i])
            facing = nn[i] @ D
            col = (shade, shade, int(shade * 0.85)) if facing >= 0 else (int(shade * 0.55), int(shade * 0.6), int(shade * 0.8))
            d.polygon([to_px(a[i]), to_px(b[i]), to_px(c[i])], fill=col)
        px, py = to_px(np.zeros(3))
        d.line([px - 9, py, px + 9, py], fill=(255, 40, 40), width=3)
        d.line([px, py - 9, px, py + 9], fill=(255, 40, 40), width=3)
        lx, ly = AXIS_LABELS[vname]
        base = (pi * PANEL + 14, 40 + PANEL - 18)
        d.line([base, (base[0] + 40, base[1])], fill=(255, 200, 80), width=2)
        d.line([base, (base[0], base[1] - 40)], fill=(120, 220, 255), width=2)
        d.text((base[0] + 44, base[1] - 9), lx, font=font(15, True), fill=(255, 200, 80))
        d.text((base[0] - 6, base[1] - 60), ly, font=font(15, True), fill=(120, 220, 255))
        d.text((pi * PANEL + PANEL - 90, 44), vname, font=font(15, True), fill=(200, 200, 200))
        d.rectangle([pi * PANEL, 40, (pi + 1) * PANEL - 1, 40 + PANEL - 1], outline=(70, 70, 80))
    return img


def main() -> None:
    out = Path(sys.argv[1])
    tiles = [render(nm) for nm in sys.argv[2:]]
    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    W, H = tiles[0].size
    sheet = Image.new("RGB", (cols * W + (cols - 1) * 6, rows * H + (rows - 1) * 6), (12, 12, 14))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * (W + 6), (i // cols) * (H + 6)))
    sheet.save(out, quality=88)
    print(out)


if __name__ == "__main__":
    main()
