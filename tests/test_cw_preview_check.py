"""The CodeWalker verification gate (qa_shots/cw_preview.py --check) must flag real changes and hard failures.

No renderer needed: these drive run_check / accept_baseline on synthetic shots in a temp dir.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def cw(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("cw_preview", REPO / "qa_shots" / "cw_preview.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.syspath_prepend(str(REPO / "qa_shots"))
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "BASELINE_ROOT", tmp_path / "baseline")
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": "abc123"})())
    return mod


def _scene(path: Path, box: tuple[int, int, int, int] | None = None) -> None:
    im = Image.new("RGB", (400, 225), (90, 110, 130))
    d = ImageDraw.Draw(im)
    d.rectangle((40, 120, 360, 200), fill=(120, 70, 60))  # a "building"
    if box:
        d.rectangle(box, fill=(200, 200, 200))           # a small prop that moved / appeared
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=92)


def _res(*names: str, errors=None, settled=True) -> dict:
    return {"load": {"errors": errors or []}, "shots": [{"out": n, "settled": settled} for n in names]}


def _mats(missing=None, textures=("wall_albedo",)) -> dict:
    return {"missing_textures": missing or {}, "shaders": {"normal": 3},
            "ydrs": [{"ydr": "a.ydr", "textures": {f"diffusesampler:{t}": "x.ytd" for t in textures}}],
            "archetypes": []}


def test_identical_render_is_same_and_small_prop_change_is_flagged(cw, tmp_path):
    out = tmp_path / "out"
    _scene(out / "p4" / "a.jpg")
    _scene(out / "p5" / "b.jpg")
    assert cw.run_check("slotx", out, _res("a", "b"), _mats()) == 0   # no baseline yet: not a failure
    (out / "materials.json").write_text(json.dumps(_mats()))          # main() writes this before --accept
    assert cw.accept_baseline("slotx", out) == 0
    meta = json.loads((tmp_path / "baseline" / "slotx" / "meta.json").read_text())
    assert meta["shots"] == 2 and meta["git_head"] == "abc123"

    assert cw.run_check("slotx", out, _res("a", "b"), _mats()) == 0
    rep = json.loads((out / "check.json").read_text())
    assert {k: v["status"] for k, v in rep["shots"].items()} == {"p4/a.jpg": "same", "p5/b.jpg": "same"}

    _scene(out / "p5" / "b.jpg", box=(200, 60, 214, 74))             # ~14x14 px object: one fence panel far away
    cw.run_check("slotx", out, _res("a", "b"), _mats(textures=("wall_albedo", "new_albedo")))
    rep = json.loads((out / "check.json").read_text())
    assert rep["shots"]["p5/b.jpg"]["status"] == "CHANGED"
    assert rep["shots"]["p4/a.jpg"]["status"] == "same"
    assert Path(rep["shots"]["p5/b.jpg"]["diff"]).exists()
    assert rep["materials"]["textures_added"] == ["new_albedo"]


def test_hard_failures_exit_2(cw, tmp_path):
    out = tmp_path / "out"
    _scene(out / "p4" / "a.jpg")
    assert cw.run_check("s", out, _res("a", errors=["x.ydr: bad"]), _mats()) == 2
    assert cw.run_check("s", out, _res("a"), _mats(missing={"wall_albedo": 2})) == 2
    assert cw.run_check("s", out, _res("a", settled=False), _mats()) == 2
    cw.accept_baseline("s", out)
    (out / "p4" / "a.jpg").unlink()
    _scene(out / "p5" / "other.jpg")
    assert cw.run_check("s", out, _res("other"), _mats()) == 2     # a baseline shot vanished
