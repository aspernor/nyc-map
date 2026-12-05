"""map-mcp driver: build Phase 2 infrastructure XMLs + compile via cw_compile.exe.

    python -B phase2_build.py --out <dir> --sectors x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04 [--all]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import phase0_cw_export as CW  # noqa: E402
from src.gis import phase1_grid as G  # noqa: E402
from src.gis import phase2_infra_compiler as P2  # noqa: E402


def parse_sectors(spec: str) -> list[tuple[int, int]]:
    out = []
    for tok in spec.split(","):
        tok = tok.strip()
        if not tok:
            continue
        import re

        m = re.fullmatch(r"(?:rome_(?:terr|infra)_)?x([+-]\d+)_y([+-]\d+)", tok)
        if not m:
            raise ValueError(f"bad sector token {tok!r}")
        out.append((int(m.group(1)), int(m.group(2))))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sectors", default="x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    out = args.out
    xml_dir = out / "xml"
    bin_dir = out / "bin"
    out.mkdir(parents=True, exist_ok=True)

    if args.all:
        sampler = P2.TerrainSampler()
        sectors = []
        for ti in G.TI:
            for tj in G.TJ:
                rs, cs = G.tile_slice(ti, tj)
                if (sampler.owner[rs, cs] > 0).any():
                    sectors.append((ti, tj))
    else:
        sectors = parse_sectors(args.sectors)

    rep = P2.export_sectors(sectors, xml_dir, log=lambda m: print(f"[{time.time()-t0:6.1f}s] {m}", flush=True))

    compiled = False
    if CW.CW_COMPILE.is_file() and (xml_dir / f"{P2.YTYP}.ytyp.xml").is_file():
        bin_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [str(CW.CW_COMPILE), "compile", str(xml_dir), str(bin_dir)],
            check=True,
        )
        compiled = True

    summary = {
        "sectors_requested": rep["sectors_requested"],
        "sectors_built": rep["sectors_built"],
        "total_triangles": rep["total_triangles"],
        "compiled": compiled,
        "xml_dir": str(xml_dir),
        "bin_dir": str(bin_dir) if compiled else None,
        "elapsed_s": round(time.time() - t0, 2),
        "sectors": [
            {
                "name": s["name"],
                "triangles": s["triangles"],
                "geometries": s["geometries"],
                "collision_children": s["collision"]["children"],
                "counts": s["counts"],
            }
            for s in rep["sectors"]
        ],
    }
    (out / "phase2_build_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
