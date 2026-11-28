"""Teach the later build steps about version 6: stadium site and arena landmarks, estate homes."""
from pathlib import Path

here = Path(__file__).resolve().parent


def patch(name, pairs):
    p = here / name
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        if new in s:
            continue
        assert s.count(old) == 1, (name, s.count(old), old[:80])
        s = s.replace(old, new)
    p.write_text(s, encoding="utf-8")
    print("patched", name)


patch("landmarks_place.py", [
    ('    if r["k"] in ("pad", "plaza"):\n        obst.append(poly_of(r["o"]))',
     '    if r["k"] in ("pad", "plaza", "site", "lm"):\n        obst.append(poly_of(r["o"]).buffer(10 if r["k"] == "lm" else 0))'),
    ('hs = [b[0] for b in keep] + [r["h"] for r in out_recs]',
     'pre = [r for r in base[1:] if r["k"] == "lm"]   # built by build_v6 (the stadium and arena)\n'
     'out_all = out_recs + pre\nhs = [b[0] for b in keep] + [r["h"] for r in out_recs]'),
    ('"version": 3, "buildings": len(keep), "landmarks": len(out_recs),',
     '"version": max(3, base[0].get("version", 3)), "buildings": len(keep), "landmarks": len(out_all),'),
    ('                for r in sorted(out_recs, key=lambda r: -r["h"])],',
     '                for r in sorted(out_all, key=lambda r: -r["h"])],'),
])
patch("city_terrain.py", [
    ('    elif r["k"] in ("plaza", "pad"):\n        cover.setdefault(r["k"], []).append(poly(r["o"]))',
     '    elif r["k"] in ("plaza", "pad"):\n        cover.setdefault(r["k"], []).append(poly(r["o"]))\n'
     '    elif r["k"] == "site":   # stadium grounds: one flat pad\n        cover.setdefault("pad", []).append(poly(r["o"]))'),
])
patch("layers.py", [
    ("# 0 other, 1 row house / brownstone, 2 apartment building, 3 house with yard or garage, 4 project tower\ncls = []\nfor i, b in enumerate(blds):\n    h, ty, g = b[0], b[1], bp[i]\n    if ty == 5:\n        cls.append(4)\n        continue\n",
     "# 0 other, 1 row house / brownstone, 2 apartment building, 3 house with yard or garage, 4 project tower, 5 estate\ncls = []\nfor i, b in enumerate(blds):\n    h, ty, g = b[0], b[1], bp[i]\n    if ty == 5:\n        cls.append(4)\n        continue\n    if ty == 6:\n        cls.append(5)\n        continue\n"),
    ("    if ty in (2, 3, 5) or not (6 <= h <= 60) or not (60 <= g.area <= 2500):",
     "    if ty in (2, 3, 5, 6) or not (6 <= h <= 60) or not (60 <= g.area <= 2500):"),
    ('    if 4 in c:\n        kind = "proj"\n', '    if 4 in c:\n        kind = "proj"\n    elif 5 in c:\n        kind = "estate"\n'),
    ('{"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "blocks": 0, "crew": 0})\n    s[{1: "row", 2: "apt", 3: "house", 4: "proj"}.get(cls[i], "x")] = s.get({1: "row", 2: "apt", 3: "house", 4: "proj"}.get(cls[i], "x"), 0) + 1',
     '{"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "estate": 0, "blocks": 0, "crew": 0})\n    s[{1: "row", 2: "apt", 3: "house", 4: "proj", 5: "estate"}.get(cls[i], "x")] = s.get({1: "row", 2: "apt", 3: "house", 4: "proj", 5: "estate"}.get(cls[i], "x"), 0) + 1'),
    ('tot = {k: sum(v.get(k, 0) for v in stats.values()) for k in ("store", "row", "apt", "house", "proj", "blocks", "crew")}',
     'tot = {k: sum(v.get(k, 0) for v in stats.values()) for k in ("store", "row", "apt", "house", "proj", "estate", "blocks", "crew")}'),
])
