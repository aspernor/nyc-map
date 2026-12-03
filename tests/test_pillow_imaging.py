"""Pillow stand-in for the ImageMagick/ffmpeg calls in the 6-inch atlas scripts (scripts/pillow_imaging.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from pillow_imaging import font_paths, parse_color, read_rgb_bytes, render_sheet, sample_hex  # noqa: E402


def test_colour_forms_match_imagemagick():
    assert parse_color("#0B1116") == (11, 17, 22, 255)
    assert parse_color("#080E12E8") == (8, 14, 18, 232)
    assert parse_color("rgba(10,14,20,0.52)") == (10, 14, 20, 133)
    assert parse_color("none") is None
    assert parse_color("white") == (255, 255, 255, 255)


def test_sheet_composite_translucent_fill_text_and_resized_image(tmp_path):
    src = tmp_path / "src.png"
    Image.new("RGB", (40, 40), (200, 0, 0)).save(src)
    out = tmp_path / "sheet.jpg"
    base = tmp_path / "base.mvg"
    base.write_text("fill '#112233' rectangle 0,0 200,20", encoding="utf-8")
    over = ["fill '#0000FF80' stroke none rectangle 0,20 100,120",
            f"stroke none font '{font_paths()[0]}' font-size 12 fill '#FFFFFF' text 120,15 'R7 \\'curb\\' 100%%'",
            "fill none stroke '#00FF00' stroke-width 2 polyline 110,30 190,30 190,110",
            "fill '#FFFF00' stroke '#000000' stroke-width 1.5 circle 150,80 154,80"]
    render_sheet(out, (200, 120), "#0B1116",
                 [("draw_file", base), ("image", src, 0, 20, (100, 100)), ("draw", over)], quality=95)
    im = Image.open(out).convert("RGB")
    assert im.size == (200, 120)
    r, g, b = im.getpixel((50, 70))  # 50 % blue over the resized red source
    assert r > 80 and b > 80 and g < 40
    assert im.getpixel((5, 5))[2] > im.getpixel((5, 5))[0]  # header bar drawn
    assert im.getpixel((150, 80))[0] > 200 and im.getpixel((150, 80))[1] > 200  # yellow pin
    assert im.crop((120, 2, 200, 18)).convert("L").getextrema()[1] > 150  # text rendered


def test_unsupported_mvg_fails_loudly(tmp_path):
    with pytest.raises(ValueError, match="unsupported"):
        render_sheet(tmp_path / "x.png", (10, 10), "#000000", [("draw", "bezier 0,0 5,5 10,0")])


def test_pixel_readers(tmp_path):
    p = tmp_path / "px.png"
    im = Image.new("RGB", (8, 4), (10, 20, 30))
    im.putpixel((7, 3), (250, 0, 0))
    im.save(p)
    buf = read_rgb_bytes(p)
    assert len(buf) == 8 * 4 * 3 and tuple(buf[-3:]) == (250, 0, 0)
    assert len(read_rgb_bytes(p, (4, 2))) == 4 * 2 * 3
    assert sample_hex(p, 0, 0, 2) == "#0A141E"
