#!/usr/bin/env python3
"""Packs all Mapillary contact sheets into a single upload-ready PDF (or N split PDFs)."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from PIL import Image


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge Mapillary contact sheets into PDF(s) for single-upload AI scanning")
    parser.add_argument("--sheets", default="refs/mapillary/_contact_sheets", help="Folder of contact sheet JPGs")
    parser.add_argument("--out", default="refs/mapillary/nyc_all_zones.pdf", help="Output PDF path")
    parser.add_argument("--split", type=int, default=1, help="Number of PDFs to split across (1 = single file, 2 = two 16-page PDFs)")
    args = parser.parse_args()

    sheet_dir = Path(args.sheets).resolve()
    jpgs = sorted(sheet_dir.glob("*.jpg"))
    if not jpgs:
        raise SystemExit(f"No contact sheets found in {sheet_dir}. Run sweep_nyc_mapillary.py first.")

    out_base = Path(args.out).resolve()
    chunk_size = math.ceil(len(jpgs) / max(1, args.split))

    for part in range(args.split):
        batch = jpgs[part * chunk_size : (part + 1) * chunk_size]
        if not batch:
            continue
        pages = [Image.open(p).convert("RGB") for p in batch]
        out_path = out_base if args.split == 1 else out_base.with_name(f"{out_base.stem}_part{part + 1}.pdf")
        pages[0].save(out_path, "PDF", resolution=100.0, save_all=True, append_images=pages[1:])
        for im in pages:
            im.close()
        mb = out_path.stat().st_size / (1024 * 1024)
        print(f"[ok] Wrote {out_path.name} ({len(batch)} pages, {mb:.2f} MB)")


if __name__ == "__main__":
    main()