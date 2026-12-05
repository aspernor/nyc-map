"""Complete, un-collapsed category contact sheets of vanilla GTA V (Enhanced) outdoor props.

    python qa_shots/prop_audit_sheets.py                 # list -> classify -> extract -> render -> compose
    python qa_shots/prop_audit_sheets.py --skip-extract --skip-render   # re-compose only

Every `.ytyp` archetype whose name matches a category prefix (longest prefix wins, so `prop_bush*` is a
planter/hedge, never a `prop_bus*` street item) is extracted with `propdump.exe` and rendered by
`qa_shots/blender_prop_tiles.py`. Damaged / LOD variants (`_dam`, `_lod` name tokens) are left out and
listed in `full_audit_index.json`. Pages hold at most 48 models; bigger categories split into
`full_audit_NN_<cat>_p1.jpg`, `_p2.jpg`, ... so nothing is truncated. Read-only for the repo.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prop_contact_sheet import BLENDER, GTA, PROPDUMP, REPO, TEXCONV, font  # noqa: E402

ROOT = Path(r"D:\nyc-map-build\prop_sheets")
AUDIT = ROOT / "audit"
PER_PAGE, COLS = 48, 6

CATEGORIES: dict[str, list[str]] = {
    "01_fences_gates": ["prop_fnc", "prop_facgate", "prop_lrggate", "prop_gate", "prop_sec_barier", "prop_sec_gate"],
    "02_barriers_bollards": ["prop_barriercrash", "prop_barrier_work", "prop_barier_conc", "prop_bollard", "prop_bikerack"],
    "03_benches_bleachers": ["prop_bench", "prop_bleachers", "prop_picnictable"],
    "04_bins_dumpsters": ["prop_bin_", "prop_dumpster", "prop_recyclebin"],
    "05_lights_street": ["prop_streetlight", "prop_traffic", "prop_parknmeter", "prop_parkingpay", "prop_bus",
                         "prop_postbox", "prop_news_disp"],
    "06_planters_hedges": ["prop_pot_plant", "prop_ld_planter", "prop_bush", "v_med_p_planter"],
    "07_rooftop_utility": ["prop_aircon", "prop_roofvent", "prop_watertower", "prop_satdish", "prop_fire_driser",
                           "prop_fire_hydrant", "prop_elecbox", "prop_cctv"],
    "08_cemetery_specialty": ["prop_gravestone", "prop_gravetomb", "prop_prlg_gravestone", "prop_scafold", "prop_parking_hut"],
}
EXCLUDE_RE = re.compile(r"_(dam|damaged|lod|slod)(_|$)|_l\d$")  # damaged swaps, LOD stand-ins, low-detail _l1/_l2 proxies
TITLES = {
    "01_fences_gates": "Fences & gates", "02_barriers_bollards": "Barriers & bollards",
    "03_benches_bleachers": "Benches, bleachers & picnic tables", "04_bins_dumpsters": "Bins & dumpsters",
    "05_lights_street": "Street lights, signals & street furniture", "06_planters_hedges": "Planters & hedges",
    "07_rooftop_utility": "Rooftop & utility", "08_cemetery_specialty": "Cemetery & specialty",
}


def classify(names: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """{category: sorted names} by longest matching prefix, plus the excluded damaged / LOD names."""
    cats: dict[str, list[str]] = {c: [] for c in CATEGORIES}
    excluded = []
    for n in sorted(set(names)):
        best = max(((len(p), c) for c, ps in CATEGORIES.items() for p in ps if n.startswith(p)), default=None)
        if best is None:
            continue
        if EXCLUDE_RE.search(n):
            excluded.append(n)
            continue
        cats[best[1]].append(n)
    return cats, excluded


def page_name(cat: str, page: int, pages: int) -> str:
    return f"full_audit_{cat}" + (f"_p{page}" if pages > 1 else "") + ".jpg"


def compose_page(cat: str, names: list[str], man: dict, tiles: Path, out: Path, page: int, pages: int, total: int) -> None:
    tw, th = Image.open(next(tiles.glob("*.png"))).size
    lab_h, gap, margin, head = 56, 8, 22, 70
    rows = math.ceil(len(names) / COLS)
    W = margin * 2 + COLS * tw + (COLS - 1) * gap
    H = margin * 2 + head + rows * (th + lab_h + gap)
    sheet = Image.new("RGB", (W, H), (28, 30, 34))
    d = ImageDraw.Draw(sheet)
    f_title, f_name, f_dim = font(32, True), font(19, True), font(17)
    first = (page - 1) * PER_PAGE + 1
    d.text((margin, margin), f"{cat[:2]}  {TITLES[cat]}  -  page {page}/{pages}  -  models {first}-{first + len(names) - 1} of {total}",
           font=f_title, fill=(255, 196, 90))
    d.text((margin, margin + 40), "vanilla GTA V Enhanced .ytyp archetypes, high LOD, 3/4 view, 1 m floor grid; W x D x H = model X x Y x Z extents",
           font=f_dim, fill=(170, 178, 190))
    for i, name in enumerate(names):
        x = margin + (i % COLS) * (tw + gap)
        y = margin + head + (i // COLS) * (th + lab_h + gap)
        rec = man.get(name) or {}
        tile = tiles / f"{name}.png"
        if tile.exists():
            sheet.paste(Image.open(tile).convert("RGB"), (x, y))
        else:
            d.rectangle([x, y, x + tw, y + th], fill=(70, 24, 24))
            why = rec.get("error") or ("no geometry" if rec.get("found") else "drawable not found")
            d.text((x + 14, y + th // 2 - 10), f"NOT RENDERED: {why}"[:40], font=f_name, fill=(255, 130, 130))
        mn, mx = rec.get("mesh_min"), rec.get("mesh_max")
        dim = f"{mx[0] - mn[0]:.2f} x {mx[1] - mn[1]:.2f} x {mx[2] - mn[2]:.2f} m" if mn and mx else "n/a"
        d.rectangle([x, y + th, x + tw, y + th + lab_h], fill=(44, 47, 53))
        nf = f_name if d.textlength(name, font=f_name) <= tw - 16 else font(16, True)
        d.text((x + 8, y + th + 5), name, font=nf, fill=(255, 255, 255))
        d.text((x + 8, y + th + 30), f"{dim}   {rec.get('tris', 0)} tris", font=f_dim, fill=(190, 200, 210))
    sheet.save(out, quality=88)


def run(cmd: list[str], log: Path) -> None:
    with log.open("w", encoding="utf-8") as fh:
        rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode
    if rc != 0:
        raise SystemExit(f"{Path(cmd[0]).name} failed rc={rc}, see {log}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-list", action="store_true", help="reuse audit/archetypes.json")
    ap.add_argument("--skip-extract", action="store_true")
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--size", type=int, default=480)
    ap.add_argument("--samples", type=int, default=32)
    a = ap.parse_args()
    AUDIT.mkdir(parents=True, exist_ok=True)
    ext, tiles = AUDIT / "extract", AUDIT / "tiles"
    if not a.skip_list and not (AUDIT / "archetypes.json").exists():
        run([str(PROPDUMP), GTA, str(AUDIT), "--list"], AUDIT / "propdump_list.log")
    rows = json.loads((AUDIT / "archetypes.json").read_text(encoding="utf-8"))
    cats, excluded = classify([r["name"] for r in rows if r.get("name")])
    all_names = [n for ns in cats.values() for n in ns]
    if not a.skip_extract:
        lst = AUDIT / "names.txt"
        lst.write_text("\n".join(all_names), encoding="utf-8")
        run([str(PROPDUMP), GTA, str(ext), "@" + str(lst)], AUDIT / "propdump.log")
        for dds in ext.glob("*/*.dds"):
            if not dds.with_suffix(".png").exists():
                subprocess.run([str(TEXCONV), "-nologo", "-y", "-ft", "png", "-f", "R8G8B8A8_UNORM", "-o", str(dds.parent), str(dds)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not a.skip_render:
        run([str(BLENDER), "-b", "--factory-startup", "--python", str(REPO / "qa_shots" / "blender_prop_tiles.py"),
             "--", str(ext), str(tiles), str(a.size), str(a.samples)], AUDIT / "blender.log")
    man = {r["name"]: r for r in json.loads((ext / "manifest.json").read_text(encoding="utf-8"))}
    index: dict = {"excluded_damaged_or_lod": excluded, "categories": {}, "not_rendered": []}
    for old in ROOT.glob("full_audit_*.jpg"):
        old.unlink()
    for cat, names in cats.items():
        pages = max(1, math.ceil(len(names) / PER_PAGE))
        files = []
        for p in range(1, pages + 1):
            chunk = names[(p - 1) * PER_PAGE:p * PER_PAGE]
            out = ROOT / page_name(cat, p, pages)
            compose_page(cat, chunk, man, tiles, out, p, pages, len(names))
            files.append(out.name)
        index["categories"][cat] = {"count": len(names), "pages": files, "models": names}
        index["not_rendered"] += [n for n in names if not (tiles / f"{n}.png").exists()]
        print(f"[audit] {cat}: {len(names)} models -> {', '.join(files)}")
    (ROOT / "full_audit_index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    print(f"[audit] {len(all_names)} models, {len(excluded)} excluded (damaged/LOD), {len(index['not_rendered'])} not rendered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
