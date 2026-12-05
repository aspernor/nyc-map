"""Pillow stand-ins for the ImageMagick / ffmpeg calls used by the atlas & blueprint scripts.

The atlas scripts (`build_all_mlo_atlases.py`, `build_full_slice_atlas.py`, `build_all_mlo_building_colors.py`,
`build_rpt_blueprints.py`) describe their labeled sheets as ImageMagick MVG draw commands. This module renders
that same MVG subset with Pillow, so the scripts run anywhere Python + Pillow run (on Windows `convert` is the
FAT->NTFS disk tool, and neither ImageMagick nor ffmpeg is assumed to be installed).

Supported MVG: `fill`, `stroke` (`#RGB[A]`, `#RRGGBB[AA]`, `rgb()/rgba()`, names, `none`), `stroke-width`,
`font`, `font-size`, `line`, `rectangle`, `roundrectangle`, `polygon`, `polyline`, `circle`, `text`.
Every `-draw` starts from ImageMagick's defaults (fill black, stroke none, stroke-width 1, font-size 12).
Shapes are drawn at `SUPERSAMPLE`x and downsampled so edges are antialiased like ImageMagick's.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, Sequence, Union

from PIL import Image, ImageColor, ImageDraw, ImageFont

SUPERSAMPLE = 2

# DejaVu (Linux) -> first existing local fallback. Text metrics differ slightly; layouts use fixed offsets.
_FONT_FALLBACKS: dict[str, tuple[str, ...]] = {
    "bold": ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/DejaVuSans-Bold.ttf",
             "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    "regular": ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/DejaVuSans.ttf",
                "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf",
                "/System/Library/Fonts/Supplemental/Arial.ttf"),
    "mono": ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", "C:/Windows/Fonts/DejaVuSansMono-Bold.ttf",
             "C:/Windows/Fonts/consolab.ttf", "C:/Windows/Fonts/courbd.ttf",
             "/System/Library/Fonts/Supplemental/Courier New Bold.ttf"),
}


def _first_existing(cands: Iterable[str]) -> str:
    for c in cands:
        if os.path.isfile(c):
            return c
    return ""  # Pillow's built-in default font is used


def font_paths() -> tuple[str, str, str]:
    """(bold, regular, mono-bold) font files that exist on this machine, forward-slashed for MVG strings."""
    return tuple(_first_existing(_FONT_FALLBACKS[k]).replace("\\", "/") for k in ("bold", "regular", "mono"))  # type: ignore[return-value]


_font_cache: dict[tuple[str, float], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _font(path: str, size: float):
    key = (path, round(size, 2))
    if key not in _font_cache:
        p = path if os.path.isfile(path) else ""
        if not p:  # a DejaVu path from a Linux script: map it by style
            low = path.lower()
            style = "mono" if "mono" in low else ("bold" if "bold" in low else "regular")
            p = _first_existing(_FONT_FALLBACKS[style])
        try:
            _font_cache[key] = ImageFont.truetype(p, size) if p else ImageFont.load_default(size)
        except OSError:
            _font_cache[key] = ImageFont.load_default(size)
    return _font_cache[key]


# ---------------------------------------------------------------------------------------------------
# Pixel access (replaces `convert img -depth 8 rgb:-` and the ffmpeg rawvideo reader)
# ---------------------------------------------------------------------------------------------------

def read_rgb_bytes(path: Union[str, Path], size: tuple[int, int] | None = None) -> bytes:
    """Packed RGB24 rows of `path`, optionally resized to `size` (exact, aspect not preserved)."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        if size and im.size != tuple(size):
            im = im.resize((int(size[0]), int(size[1])), Image.Resampling.BICUBIC)
        return im.tobytes()


def sample_hex(path: Union[str, Path], x: int, y: int, sz: int = 5) -> str:
    """Mean colour of the `sz`x`sz` patch whose top-left is (x, y), as `#RRGGBB` (clipped to the image)."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(im.width, x0 + sz), min(im.height, y0 + sz)
        if x1 <= x0 or y1 <= y0:
            x0, y0, x1, y1 = max(0, im.width - sz), max(0, im.height - sz), im.width, im.height
        mean = im.crop((x0, y0, x1, y1)).reduce((x1 - x0, y1 - y0)).getpixel((0, 0))  # box average
    r, g, b = mean[:3]
    return f"#{r:02X}{g:02X}{b:02X}"


# ---------------------------------------------------------------------------------------------------
# MVG subset renderer
# ---------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r"'((?:\\.|[^'\\])*)'|\"((?:\\.|[^\"\\])*)\"|(\S+)")
_POINT = re.compile(r"^(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?),(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)$")


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s).replace("%%", "%")


def _tokens(text: str) -> list[tuple[str, str]]:
    out = []
    for m in _TOKEN.finditer(text):
        if m.group(1) is not None:
            out.append(("str", _unescape(m.group(1))))
        elif m.group(2) is not None:
            out.append(("str", _unescape(m.group(2))))
        else:
            out.append(("tok", m.group(3)))
    return out


def parse_color(spec: str) -> tuple[int, int, int, int] | None:
    s = spec.strip()
    if s.lower() in ("none", "transparent"):
        return None
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)", s, re.I)
    if m:
        a = m.group(4)
        alpha = 255 if a is None else (round(float(a) * 255) if float(a) <= 1.0 else round(float(a)))
        return (round(float(m.group(1))), round(float(m.group(2))), round(float(m.group(3))), alpha)
    if s.startswith("#"):
        h = s[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            h += "FF"
        if len(h) == 8:
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4, 6))  # type: ignore[return-value]
        raise ValueError(f"bad colour {spec!r}")
    r, g, b = ImageColor.getrgb(s)[:3]
    return (r, g, b, 255)


class _State:
    def __init__(self) -> None:
        self.fill: tuple[int, int, int, int] | None = (0, 0, 0, 255)
        self.stroke: tuple[int, int, int, int] | None = None
        self.stroke_width = 1.0
        self.font = ""
        self.font_size = 12.0


class MvgCanvas:
    """An RGBA canvas that executes MVG draw lists and image composites, then saves like `convert`."""

    def __init__(self, width: int, height: int, background: str = "#000000", supersample: int = SUPERSAMPLE) -> None:
        self.w, self.h, self.s = int(width), int(height), max(1, int(supersample))
        bg = parse_color(background) or (0, 0, 0, 0)
        self.img = Image.new("RGBA", (self.w * self.s, self.h * self.s), bg)

    # -- compositing -------------------------------------------------------------------------------
    def composite_image(self, path: Union[str, Path], x: int, y: int, size: tuple[int, int] | None = None) -> None:
        with Image.open(path) as src:
            src = src.convert("RGBA")
            tw, th = (size or src.size)
            src = src.resize((int(tw) * self.s, int(th) * self.s), Image.Resampling.LANCZOS)
            self.img.alpha_composite(src, (int(x) * self.s, int(y) * self.s))

    # -- drawing -----------------------------------------------------------------------------------
    def _paint(self, bbox: tuple[float, float, float, float], color: tuple[int, int, int, int], fn) -> None:
        """Run `fn(draw, ox, oy)` on an opaque or translucent layer (alpha-blended like ImageMagick)."""
        if color[3] >= 255:
            fn(ImageDraw.Draw(self.img), 0.0, 0.0)
            return
        pad = 4 + int(self.s * 4)
        x0 = max(0, int(bbox[0]) - pad)
        y0 = max(0, int(bbox[1]) - pad)
        x1 = min(self.img.width, int(bbox[2]) + pad + 1)
        y1 = min(self.img.height, int(bbox[3]) + pad + 1)
        if x1 <= x0 or y1 <= y0:
            return
        layer = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        fn(ImageDraw.Draw(layer), -x0, -y0)
        self.img.alpha_composite(layer, (x0, y0))

    def _pts(self, pts: Sequence[tuple[float, float]], ox: float = 0.0, oy: float = 0.0) -> list[tuple[float, float]]:
        return [(px * self.s + ox, py * self.s + oy) for px, py in pts]

    def _bbox(self, pts: Sequence[tuple[float, float]], grow: float = 0.0) -> tuple[float, float, float, float]:
        xs = [p[0] * self.s for p in pts]
        ys = [p[1] * self.s for p in pts]
        g = grow * self.s
        return (min(xs) - g, min(ys) - g, max(xs) + g, max(ys) + g)

    def _shape(self, kind: str, pts: list[tuple[float, float]], st: _State, extra: float = 0.0) -> None:
        sw = max(1, round(st.stroke_width * self.s))
        if kind in ("polygon", "polyline", "rectangle", "roundrectangle", "circle") and st.fill is not None and not (kind == "polyline" and len(pts) < 3):
            def do_fill(d, ox, oy, kind=kind):
                q = self._pts(pts, ox, oy)
                if kind == "rectangle":
                    d.rectangle([q[0], q[1]], fill=st.fill)
                elif kind == "roundrectangle":
                    d.rounded_rectangle([q[0], q[1]], radius=extra * self.s, fill=st.fill)
                elif kind == "circle":
                    r = extra * self.s
                    d.ellipse([q[0][0] - r, q[0][1] - r, q[0][0] + r, q[0][1] + r], fill=st.fill)
                else:
                    d.polygon(q, fill=st.fill)
            self._paint(self._bbox(pts if kind != "circle" else [(pts[0][0] - extra, pts[0][1] - extra), (pts[0][0] + extra, pts[0][1] + extra)]), st.fill, do_fill)
        line_color = st.stroke if st.stroke is not None else (st.fill if kind == "line" else None)
        if line_color is None:
            return
        grow = st.stroke_width

        def do_stroke(d, ox, oy, kind=kind):
            q = self._pts(pts, ox, oy)
            if kind == "rectangle":
                d.rectangle([q[0], q[1]], outline=line_color, width=sw)
            elif kind == "roundrectangle":
                d.rounded_rectangle([q[0], q[1]], radius=extra * self.s, outline=line_color, width=sw)
            elif kind == "circle":
                r = extra * self.s
                d.ellipse([q[0][0] - r, q[0][1] - r, q[0][0] + r, q[0][1] + r], outline=line_color, width=sw)
            elif kind == "polygon":
                d.line(q + [q[0]], fill=line_color, width=sw, joint="curve")
            else:
                d.line(q, fill=line_color, width=sw, joint="curve")
        bb_pts = pts if kind != "circle" else [(pts[0][0] - extra, pts[0][1] - extra), (pts[0][0] + extra, pts[0][1] + extra)]
        self._paint(self._bbox(bb_pts, grow), line_color, do_stroke)

    def _text(self, x: float, y: float, s: str, st: _State) -> None:
        if st.fill is None and st.stroke is None:
            return
        font = _font(st.font, st.font_size * self.s)
        stroke_w = round(st.stroke_width * self.s) if st.stroke is not None else 0
        fill = st.fill or (0, 0, 0, 0)
        l, t, r, b = ImageDraw.Draw(self.img).textbbox((x * self.s, y * self.s), s, font=font, anchor="ls", stroke_width=stroke_w)

        def do_text(d, ox, oy):
            d.text((x * self.s + ox, y * self.s + oy), s, font=font, fill=fill, anchor="ls",
                   stroke_width=stroke_w, stroke_fill=st.stroke if stroke_w else None)
        alpha = min(c[3] for c in (st.fill, st.stroke) if c is not None)
        self._paint((l, t, r, b), (0, 0, 0, alpha), do_text)

    def draw_mvg(self, mvg: Union[str, Sequence[str]]) -> None:
        """Execute one `-draw` worth of MVG (a string or a list of command lines)."""
        text = mvg if isinstance(mvg, str) else "\n".join(mvg)
        toks = _tokens(text)
        st = _State()
        i, n = 0, len(toks)

        def need(k: int) -> list[tuple[str, str]]:
            if i + k > n:
                raise ValueError(f"MVG: truncated command near token {i}")
            return toks[i:i + k]

        def pt(tok: tuple[str, str]) -> tuple[float, float]:
            m = _POINT.match(tok[1])
            if tok[0] != "tok" or not m:
                raise ValueError(f"MVG: expected x,y but got {tok[1]!r}")
            return float(m.group(1)), float(m.group(2))

        while i < n:
            kind, word = toks[i]
            key = word.lower()
            i += 1
            if kind != "tok":
                raise ValueError(f"MVG: unexpected string {word!r}")
            if key in ("fill", "stroke"):
                (val,) = need(1)
                i += 1
                setattr(st, key, parse_color(val[1]))
            elif key == "stroke-width":
                (val,) = need(1)
                i += 1
                st.stroke_width = float(val[1])
            elif key == "font-size":
                (val,) = need(1)
                i += 1
                st.font_size = float(val[1])
            elif key == "font":
                (val,) = need(1)
                i += 1
                st.font = val[1]
            elif key in ("line", "rectangle"):
                a, b = need(2)
                i += 2
                self._shape(key, [pt(a), pt(b)], st)
            elif key == "roundrectangle":
                a, b, r = need(3)
                i += 3
                self._shape(key, [pt(a), pt(b)], st, extra=pt(r)[0])
            elif key == "circle":
                a, b = need(2)
                i += 2
                c, e = pt(a), pt(b)
                self._shape(key, [c], st, extra=((c[0] - e[0]) ** 2 + (c[1] - e[1]) ** 2) ** 0.5)
            elif key in ("polygon", "polyline"):
                pts = []
                while i < n and toks[i][0] == "tok" and _POINT.match(toks[i][1]):
                    pts.append(pt(toks[i]))
                    i += 1
                if len(pts) >= 2:
                    self._shape(key, pts, st)
            elif key == "text":
                a, s = need(2)
                i += 2
                x, y = pt(a)
                self._text(x, y, s[1], st)
            else:
                raise ValueError(f"MVG: unsupported command {word!r}")

    def draw_mvg_file(self, path: Union[str, Path]) -> None:
        self.draw_mvg(Path(path).read_text(encoding="utf-8"))

    def save(self, out_path: Union[str, Path], quality: int | None = None) -> None:
        out = self.img.resize((self.w, self.h), Image.Resampling.LANCZOS) if self.s > 1 else self.img
        out_path = Path(out_path)
        if out_path.suffix.lower() in (".jpg", ".jpeg"):
            # `-sampling-factor 4:4:4` == no chroma subsampling
            out.convert("RGB").save(out_path, quality=quality or 92, subsampling=0, optimize=True)
        else:
            out.convert("RGB").save(out_path)


def render_sheet(
    out_path: Union[str, Path],
    size: tuple[int, int],
    background: str,
    steps: Sequence[tuple],
    *,
    quality: int | None = None,
) -> None:
    """`convert -size WxH xc:BG [-draw @mvg | img -geometry +x+y -composite]... out` in Pillow.

    steps: ("draw", mvg_text_or_lines) | ("draw_file", path) | ("image", path, x, y[, (w, h)])
    """
    cv = MvgCanvas(size[0], size[1], background)
    for st in steps:
        if st[0] == "draw":
            cv.draw_mvg(st[1])
        elif st[0] == "draw_file":
            cv.draw_mvg_file(st[1])
        elif st[0] == "image":
            cv.composite_image(st[1], st[2], st[3], st[4] if len(st) > 4 else None)
        else:
            raise ValueError(f"unknown step {st[0]!r}")
    cv.save(out_path, quality=quality)
