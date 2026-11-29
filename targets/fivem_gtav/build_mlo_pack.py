"""Build all 3 standalone, Tebex-ready NYC MLO resources into ``D:\\nyc-map-build\\fivem_out\\resources\\``.

Each MLO resource (Housing Project Tower, Corner Bodega, Public School) compiles
independently with its own `.ytyp`, `.ymap`, room-tagged `.ybn`, `.ydr`s, and `.ytd`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.master_ir.mlo_builder import (
    build_corner_bodega_mlo_ir,
    build_housing_project_mlo_ir,
    build_public_school_mlo_ir,
)
from src.master_ir.pbr_library import DEFAULT_PALETTE, generate_pbr_palette
from targets.fivem_gtav.compiler.compile_mlo import compile_mlo_to_fivem

DEFAULT_IR_ROOT = Path(r"D:\nyc-map-build\master_ir_mlos")
DEFAULT_FIVEM_OUT = Path(r"D:\nyc-map-build\fivem_out\resources")


def build_mlo_pack(
    ir_root: Path = DEFAULT_IR_ROOT,
    out_root: Path = DEFAULT_FIVEM_OUT,
    *,
    game: str = "gta5_enhanced",
) -> dict[str, Any]:
    ir_root = Path(ir_root)
    out_root = Path(out_root)
    pbr_dir = ir_root / "shared_pbr"
    generate_pbr_palette(DEFAULT_PALETTE, pbr_dir, 512)

    ox, oy, oz = -1080.0, 1120.0, 2.0
    specs = [
        ("city_mlo_pleasant_towers", "pleasant_towers_mlo", build_housing_project_mlo_ir, (ox, oy, oz), 0.0),
        ("city_mlo_harlem_bodega", "harlem_bodega_mlo", build_corner_bodega_mlo_ir, (ox - 28.0, oy - 10.0, oz), 90.0),
        ("city_mlo_harlem_school", "harlem_school_mlo", build_public_school_mlo_ir, (ox + 28.0, oy - 8.0, oz), 270.0),
    ]
    reports: dict[str, Any] = {}
    for res_name, mlo_id, builder_fn, pos, hdg in specs:
        ir_dir = ir_root / mlo_id
        builder_fn(ir_dir, mlo_id=mlo_id, world_position=pos, heading_deg=hdg, pbr_dir=pbr_dir)
        reports[res_name] = compile_mlo_to_fivem(ir_dir, out_root / res_name, game=game)
    return reports


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", default="gta5_enhanced", choices=("gta5_enhanced", "gta5"))
    args = parser.parse_args()
    reps = build_mlo_pack(game=args.game)
    print(json.dumps({k: {"rooms": v["room_count"], "portals": v["portal_count"], "pos": v["world_position"]} for k, v in reps.items()}, indent=2))


if __name__ == "__main__":
    main()
