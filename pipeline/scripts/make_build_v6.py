"""Write build_v6.py from build_v4.py: the trimmed New Jersey (estates, stadium, wooded edge), the v6 layout files."""
from pathlib import Path

here = Path(__file__).resolve().parent
s = (here / "build_v4.py").read_text(encoding="utf-8")


def rep(old, new, count=1):
    global s
    n = s.count(old)
    assert n == count, (n, old[:90])
    s = s.replace(old, new)


rep('"""RP layout build: whole buildings only,', '"""Version 6 RP layout build (New Jersey trimmed to estates, waterfront spots and a stadium): whole buildings only,')
rep('tiles = rd(WORK / "tiles_v4.json")\nland_game = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)\n',
    'tiles = rd(WORK / "tiles_v6.json")\nland_game = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)\n'
    'D6 = rd(WORK / "designed_v6.json")\n'
    'P6 = lambda o: Polygon(list(zip(o[0::2], o[1::2])))  # noqa: E731\n'
    'site_poly = unary_union([P6(o) for o in D6["site"]]) if D6.get("site") else Polygon()\n'
    'stadium_poly = P6(D6["stadium"]["o"]) if D6.get("stadium") else None\n'
    'arena_poly = P6(D6["arena"]["o"]) if D6.get("arena") else None\n'
    'lot_polys = [P6(o) for o in D6.get("lots", [])]\n')
# expressways stop at the stadium lots
rep("    g = sscale(m, SCALE, SCALE, origin=(0, 0)).intersection(land_game.buffer(-6))\n",
    "    g = sscale(m, SCALE, SCALE, origin=(0, 0)).intersection(land_game.buffer(-6)).difference(site_poly.buffer(8))\n")
rep("carve = unary_union([corridor, pad, plaza, el_corr])", "carve = unary_union([corridor, pad, plaza, el_corr, site_poly])")
rep('load(["b_*.json", "v2b_*.json", "v3b_*.json", "v4b_*.json"])', 'load(["b_*.json", "v2b_*.json", "v3b_*.json", "v4b_*.json", "v6b_*.json"])')
rep('load(["r_*.json", "v2r_*.json", "v3r_*.json", "v4r_*.json"])', 'load(["r_*.json", "v2r_*.json", "v3r_*.json", "v4r_*.json", "v6r_*.json"])')
rep('"wood" if t.get("natural") == "wood" else "park")', '"wood" if t.get("natural") == "wood" or t.get("landuse") == "forest" else "park")')
# estate homes get their own type (6) so the property layer can show them
rep("        h, ty, name = bmeta[idx]\n        buildings.append([round(h, 1), ty] + flat(g))\n",
    "        h, ty, name = bmeta[idx]\n        if t.get(\"estate\") and ty in (0, 4) and g.area >= 120:\n            ty = 6\n"
    "        buildings.append([round(h, 1), ty] + flat(g))\n")
# the wooded strip along New Jersey's new inland edge
rep("features = {}\nfor k, parts in feat_parts.items():",
    'feat_parts["wood"] += [P6(o) for o in D6.get("nj_wood", [])]\nfeatures = {}\nfor k, parts in feat_parts.items():')
rep("    u = u.intersection(land_game.buffer(-1)).difference(pad).difference(plaza).simplify(0.8)",
    "    u = u.intersection(land_game.buffer(-1)).difference(pad).difference(plaza).difference(site_poly).simplify(0.8)")
rep("    g = ln.intersection(land_game).difference(pad)\n", "    g = ln.intersection(land_game).difference(pad).difference(site_poly.buffer(-1))\n")
rep('designed = rd(WORK / "designed_v4.json")', 'designed = D6')
# Midtown ferry from Weehawken
rep("for a, b in [((40.6437, -74.0739), (40.7015, -74.0130)), ((40.6895, -74.0168), (40.7013, -74.0115))]:",
    "for a, b in [((40.6437, -74.0739), (40.7015, -74.0130)), ((40.6895, -74.0168), (40.7013, -74.0115)), ((40.7770, -74.0130), (40.7595, -74.0045))]:")
rep('("Bushwick", 40.6944, -73.9213), ("Jersey City", 40.7178, -74.0431), ("Hoboken", 40.7440, -74.0324),\n    ("Weehawken", 40.7695, -74.0204), ("Fort Lee", 40.8509, -73.9701),',
    '("Bushwick", 40.6944, -73.9213), ("Exchange Place", 40.7163, -74.0335), ("Hoboken", 40.7440, -74.0324),\n'
    '    ("Weehawken", 40.7695, -74.0204), ("Port Imperial", 40.7800, -74.0110), ("Edgewater", 40.8270, -73.9760),\n'
    '    ("Fort Lee", 40.8509, -73.9701), ("Liberty State Park", 40.7040, -74.0545), ("Palisades Estates", 40.9550, -73.9250),')
rep('    places.append({"n": name, "x": round(x, 1), "y": round(y, 1)})\n',
    '    places.append({"n": name, "x": round(x, 1), "y": round(y, 1)})\n'
    'if stadium_poly is not None:\n'
    '    _c = stadium_poly.centroid\n'
    '    places.append({"n": "Meadowlands", "x": round(_c.x, 1), "y": round(_c.y + 190, 1)})\n')
rep("from pois_v4 import POIS, SAFE_CATS, SAFE_WORDS  # noqa: E402  (version 4 list replaces the one above)",
    "from pois_v6 import POIS, SAFE_CATS, SAFE_WORDS  # noqa: E402  (version 6 list replaces the one above)\n"
    "ANCHOR = {}\n"
    "if stadium_poly is not None:\n"
    "    ANCHOR['@stadium'] = (stadium_poly.centroid.x, stadium_poly.centroid.y)\n"
    "if arena_poly is not None:\n"
    "    ANCHOR['@arena'] = (arena_poly.centroid.x, arena_poly.centroid.y)\n"
    "if lot_polys:\n"
    "    _l = max(lot_polys, key=lambda q: q.area).representative_point()\n"
    "    ANCHOR['@lot'] = (_l.x, _l.y)")
rep("for cat, name, lat, lon, desc in POIS:\n    x, y = snap(lat, lon)\n",
    "for cat, name, lat, lon, desc in POIS:\n    if isinstance(lat, str):\n        if lat not in ANCHOR:\n            continue\n        x, y = ANCHOR[lat]\n    else:\n        x, y = snap(lat, lon)\n")
rep('"scale": SCALE, "pitch": PITCH, "window": WINDOW, "gridDeg": 29.0, "version": 5,',
    '"scale": SCALE, "pitch": PITCH, "window": WINDOW, "gridDeg": 29.0, "version": 6,\n'
    '    "nj": D6.get("nj_counts"), "estateBlocks": D6.get("estates"), "estateHomes": sum(1 for b in buildings if b[1] == 6),')
rep("recs += [{\"k\": \"place\", **p} for p in places]\n",
    "if not site_poly.is_empty:\n"
    "    recs.append({\"k\": \"site\", \"o\": flat(site_poly)})\n"
    "    recs += [{\"k\": \"lot\", \"o\": flat(q)} for q in lot_polys]\n"
    "for poly_, nm, real, hh in ((stadium_poly, 'Meadows Stadium', 'MetLife Stadium, Meadowlands', 46.0), (arena_poly, 'Meadows Arena', 'Meadowlands Arena', 30.0)):\n"
    "    if poly_ is not None:\n"
    "        recs.append({\"k\": \"lm\", \"n\": nm, \"real\": real, \"style\": \"arena\", \"h\": hh, \"o\": flat(poly_), \"parts\": [],\n"
    "                     \"x\": round(poly_.centroid.x, 1), \"y\": round(poly_.centroid.y, 1), \"moved\": 0})\n"
    "recs += [{\"k\": \"place\", **p} for p in places]\n")
(here / "build_v6.py").write_text(s, encoding="utf-8")
print("wrote build_v6.py")
