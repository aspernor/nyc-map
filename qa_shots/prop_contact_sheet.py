"""Labelled contact sheet of vanilla GTA V (Enhanced) props, straight from the game archives.

    python qa_shots/prop_contact_sheet.py                      # Wave-1 prop_map shortlist (below)
    python qa_shots/prop_contact_sheet.py --skip-extract       # re-render / re-label only

1. `propdump.exe` (D:/nyc-map-build/tools/propdump, CodeWalker.Core) exports each archetype's high-LOD
   drawable to OBJ + its diffuse textures (DDS -> PNG via texconv); fragments are assembled on their bones.
2. Headless Blender (`qa_shots/blender_prop_tiles.py`) renders a 3/4 tile per prop over a 1 m grid.
3. Pillow lays the tiles out by group, labelled with the model name and its W x D x H in metres
   (model-space mesh extents: W = X, D = Y, H = Z).
Read-only: nothing in the repo's prop_map or builds is touched.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
ROOT = Path(r"D:\nyc-map-build\prop_sheets")
PROPDUMP = Path(r"D:\nyc-map-build\tools\CodeWalker\CodeWalker\propdump.exe")
TEXCONV = Path(r"D:\nyc-map-build\tools\texconv.exe")
BLENDER = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
GTA = r"D:\Program Files (x86)\Epic Games\GTAVEnhanced"

SHORTLIST: dict[str, list[str]] = {
    "Bike racks": ["prop_bikerack_1a", "prop_bikerack_2"],
    "Parking pay kiosk": ["prop_parkingpay", "prop_parknmeter_02"],
    "Planters": ["prop_ld_planter1a", "prop_ld_planter2a", "prop_ld_planter3a", "prop_pot_plant_01a", "prop_pot_plant_05a"],
    "Bleachers": ["prop_bleachers_01", "prop_bleachers_02", "prop_bleachers_03", "prop_bleachers_04", "prop_bleachers_05"],
    "Bus stop sign & shelters": ["prop_bus_stop_sign", "prop_busstop_04", "prop_busstop_05"],
    "Fences & gates": ["prop_fncres_01a", "prop_fncres_02a", "prop_fncres_06a", "prop_fncsec_01a", "prop_fncsec_01gate",
                       "prop_fncwood_16a", "prop_fnccorgm_01a", "prop_sec_barrier_ld_01a", "prop_facgate_01"],
    "NYC roof / wall / cemetery": ["prop_watertower01", "prop_watertower02", "prop_fire_driser_1a", "prop_fire_driser_1b",
                                   "prop_gravestones_01a", "prop_gravetomb_01a", "prop_cs_gravyard_gate_l"],
}


def run(cmd: list[str], log: Path) -> None:
    with log.open("w", encoding="utf-8") as fh:
        rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode
    if rc != 0:
        raise SystemExit(f"{cmd[0]} failed rc={rc}, see {log}")


def extract(names: list[str], ext: Path) -> None:
    run([str(PROPDUMP), GTA, str(ext), *names], ROOT / "propdump.log")
    for dds in ext.glob("*/*.dds"):
        subprocess.run([str(TEXCONV), "-nologo", "-y", "-ft", "png", "-f", "R8G8B8A8_UNORM", "-o", str(dds.parent), str(dds)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for f in (("consolab.ttf" if bold else "consola.ttf"), ("arialbd.ttf" if bold else "arial.ttf")):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def compose(ext: Path, tiles: Path, out: Path, cols: int = 5) -> dict[str, str]:
    man = {r["name"]: r for r in json.loads((ext / "manifest.json").read_text(encoding="utf-8"))}
    tw, th = Image.open(next(tiles.glob("*.png"))).size
    lab_h, head_h, gap, margin = 58, 46, 10, 24
    f_head, f_name, f_dim, f_title = font(26, True), font(21, True), font(19), font(34, True)
    rows = [(g, names[i:i + cols]) for g, names in SHORTLIST.items() for i in range(0, len(names), cols)]
    n_heads = len(SHORTLIST)
    W = margin * 2 + cols * tw + (cols - 1) * gap
    H = margin * 2 + 60 + n_heads * head_h + len(rows) * (th + lab_h + gap)
    sheet = Image.new("RGB", (W, H), (28, 30, 34))
    d = ImageDraw.Draw(sheet)
    d.text((margin, margin), "Wave-1 prop_map shortlist  -  vanilla GTA V Enhanced models (high LOD, 3/4 view, 1 m grid)",
           font=f_title, fill=(235, 235, 235))
    y = margin + 60
    dims: dict[str, str] = {}
    last_group = None
    for group, names in rows:
        if group != last_group:
            d.text((margin, y + 8), group.upper(), font=f_head, fill=(255, 196, 90))
            y += head_h
            last_group = group
        for i, name in enumerate(names):
            x = margin + i * (tw + gap)
            rec = man.get(name) or {}
            tile = tiles / f"{name}.png"
            if tile.exists():
                sheet.paste(Image.open(tile).convert("RGB"), (x, y))
            else:
                d.rectangle([x, y, x + tw, y + th], fill=(70, 20, 20))
                d.text((x + 20, y + th // 2), "NOT FOUND IN ARCHIVES", font=f_name, fill=(255, 120, 120))
            mn, mx = rec.get("mesh_min"), rec.get("mesh_max")
            dim = (f"{mx[0] - mn[0]:.2f} x {mx[1] - mn[1]:.2f} x {mx[2] - mn[2]:.2f} m" if mn and mx else "n/a")
            dims[name] = dim
            d.rectangle([x, y + th, x + tw, y + th + lab_h], fill=(44, 47, 53))
            d.text((x + 10, y + th + 5), name, font=f_name, fill=(255, 255, 255))
            d.text((x + 10, y + th + 31), f"W x D x H  {dim}   {rec.get('tris', 0)} tris", font=f_dim, fill=(190, 200, 210))
        y += th + lab_h + gap
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=90)
    return dims


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-extract", action="store_true")
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--size", type=int, default=520)
    ap.add_argument("--out", default=str(ROOT / "wave1_prop_shortlist.jpg"))
    a = ap.parse_args()
    ext, tiles = ROOT / "extract", ROOT / "tiles"
    names = [n for ns in SHORTLIST.values() for n in ns]
    if not a.skip_extract:
        extract(names, ext)
    if not a.skip_render:
        run([str(BLENDER), "-b", "--factory-startup", "--python", str(REPO / "qa_shots" / "blender_prop_tiles.py"),
             "--", str(ext), str(tiles), str(a.size)], ROOT / "blender.log")
    dims = compose(ext, tiles, Path(a.out))
    (ROOT / "wave1_prop_shortlist_dims.json").write_text(json.dumps(dims, indent=1), encoding="utf-8")
    print(f"[sheet] {a.out}  ({len(dims)} props)")
    for n, dm in dims.items():
        print(f"  {n:28s} {dm}")


if __name__ == "__main__":
    sys.exit(main())
