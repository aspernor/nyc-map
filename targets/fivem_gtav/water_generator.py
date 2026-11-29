"""Generate city_world_loader's water.xml: a grid of sea-level water quads over the world bounds.

The quads cover the same area as ``Config.WorldBounds`` in ``city_world_loader/config.lua``, so the
sea reaches every edge of the playable world (Coney Island, the Rockaways, the outer harbour and
the open water beyond the city). Land sits above the quads and hides them.

Usage (from the repo root)::

    D:\\nyc-map-build\\.venv\\Scripts\\python.exe -B -m targets.fivem_gtav.water_generator
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

LOADER = Path(__file__).resolve().parent / "resources" / "city_world_loader"
CONFIG_LUA = LOADER / "config.lua"
WATER_XML = LOADER / "data" / "water.xml"
QUAD_SIZE_M = 1000.0
SEA_LEVEL_Z = 0.0
ALPHA = 26  # matches the quads the game already loaded in testing


def world_bounds(config_lua: Path = CONFIG_LUA) -> tuple[float, float, float, float]:
    """Read (minX, minY, maxX, maxY) from ``Config.WorldBounds`` in config.lua."""
    text = Path(config_lua).read_text(encoding="utf-8")
    block = re.search(r"Config\.WorldBounds\s*=\s*\{([^}]*)\}", text)
    if not block:
        raise ValueError(f"Config.WorldBounds not found in {config_lua}")
    values = dict(re.findall(r"(minX|minY|maxX|maxY)\s*=\s*(-?[\d.]+)", block.group(1)))
    return tuple(float(values[k]) for k in ("minX", "minY", "maxX", "maxY"))  # type: ignore[return-value]


def _quad(min_x: float, max_x: float, min_y: float, max_y: float) -> str:
    return (
        "    <Item>\n"
        f'      <minX value="{min_x:.1f}" />\n'
        f'      <maxX value="{max_x:.1f}" />\n'
        f'      <minY value="{min_y:.1f}" />\n'
        f'      <maxY value="{max_y:.1f}" />\n'
        '      <Type value="0" />\n'
        '      <IsInvisible value="false" />\n'
        '      <HasLimitedDepth value="false" />\n'
        f'      <z value="{SEA_LEVEL_Z:.1f}" />\n'
        f'      <a1 value="{ALPHA}" />\n'
        f'      <a2 value="{ALPHA}" />\n'
        f'      <a3 value="{ALPHA}" />\n'
        f'      <a4 value="{ALPHA}" />\n'
        '      <NoStencil value="false" />\n'
        "    </Item>\n"
    )


def build_water_xml(min_x: float, min_y: float, max_x: float, max_y: float, size: float = QUAD_SIZE_M) -> str:
    """Return water.xml text with square quads tiling [min_x, max_x] x [min_y, max_y]."""
    items = []
    x = min_x
    while x < max_x:
        y = min_y
        while y < max_y:
            items.append(_quad(x, min(x + size, max_x), y, min(y + size, max_y)))
            y += size
        x += size
    return '<?xml version="1.0" encoding="UTF-8"?>\n<WaterData>\n  <WaterQuads>\n' + "".join(items) + "  </WaterQuads>\n</WaterData>\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=WATER_XML)
    args = parser.parse_args()
    min_x, min_y, max_x, max_y = world_bounds()
    text = build_water_xml(min_x, min_y, max_x, max_y)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {args.out} with {text.count('<Item>')} quads over x {min_x:.0f}..{max_x:.0f}, y {min_y:.0f}..{max_y:.0f}")


if __name__ == "__main__":
    main()
