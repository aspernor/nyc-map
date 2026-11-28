"""Real ground elevation (metres above sea level) from the downloaded terrarium tiles (USGS-based, bare earth)."""
import math
from pathlib import Path

from PIL import Image

Z = 12
_DIR = Path(__file__).resolve().parent.parent / "dl_terrain"
_tiles = {}


def _tile(tx, ty):
    key = (tx, ty)
    if key not in _tiles:
        f = _DIR / f"t_12_{tx}_{ty}.png"
        _tiles[key] = Image.open(f).convert("RGB").load() if f.exists() else None
    return _tiles[key]


def _px(xx, yy):
    t = _tile(int(xx) // 256, int(yy) // 256)
    if t is None:
        return 0.0
    r, g, b = t[int(xx) % 256, int(yy) % 256]
    return (r * 256 + g + b / 256) - 32768


def elev(lat, lon):
    n = 2 ** Z * 256
    X = (lon + 180) / 360 * n - 0.5
    la = math.radians(lat)
    Y = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n - 0.5
    x0, y0 = math.floor(X), math.floor(Y)
    fx, fy = X - x0, Y - y0
    return (_px(x0, y0) * (1 - fx) * (1 - fy) + _px(x0 + 1, y0) * fx * (1 - fy) +
            _px(x0, y0 + 1) * (1 - fx) * fy + _px(x0 + 1, y0 + 1) * fx * fy)
