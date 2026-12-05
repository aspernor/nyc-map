r"""Phase 2 citywide infrastructure build CLI.

Builds 512 m infrastructure sectors (rome_infra_x+XX_y+YY) aligned 1-to-1 with Phase 1's 0F terrain.

Examples:
    python -B pipeline/scripts/phase2_build_infra.py --sectors x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04
    python -B pipeline/scripts/phase2_build_infra.py --all
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import phase1_grid as G  # noqa: E402
from src.gis import phase2_infra_compiler as P2  # noqa: E402


def parse_sectors(spec: str) -> list[tuple[int, int]]:
    out = []
    for tok in spec.split(","):
        tok = tok.strip()
        if not tok:
            continue
        m = re.fullmatch(r"(?:rome_(?:terr|infra)_)?x([+-]\d+)_y([+-]\d+)", tok)
        if not m:
            raise ValueError(f"bad sector token {tok!r}; expected e.g. x+02_y+03")
        out.append((int(m.group(1)), int(m.group(2))))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sectors", default="x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04")
    ap.add_argument("--all", action="store_true", help="Build all 63 active Phase 1 sectors")
    ap.add_argument("--out", type=Path, default=P2.OUT / "xml")
    args = ap.parse_args()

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

    rep = P2.export_sectors(sectors, args.out)
    print(json.dumps({k: rep[k] for k in ("sectors_requested", "sectors_built", "total_triangles", "elapsed_s")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
