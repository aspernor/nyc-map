"""Write the chosen projects (boundaries from NYC Open Data) to work/projects_chosen.json."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK
CHOSEN = {
 "Bronx": ["PATTERSON", "MELROSE", "HIGHBRIDGE GARDENS", "MITCHEL", "FOREST", "SAINT MARY'S PARK", "ADAMS", "MORRIS I", "MILL BROOK", "MCKINLEY"],
 "Manhattan": ["POLO GROUNDS TOWERS", "GRANT", "SAINT NICHOLAS", "WAGNER", "JEFFERSON", "WASHINGTON", "TAFT", "KING TOWERS", "SMITH", "BARUCH"],
 "Brooklyn": ["VAN DYKE I", "BROWNSVILLE", "HOWARD", "PINK", "CYPRESS HILLS", "BREUKELEN", "MARCY", "SUMNER", "GRAVESEND", "SURFSIDE GARDENS"],
 "Queens": ["QUEENSBRIDGE NORTH", "QUEENSBRIDGE SOUTH", "RAVENSWOOD", "ASTORIA", "WOODSIDE", "BEACH 41ST STREET-BEACH CHANNEL DRIVE", "OCEAN BAY APARTMENTS (OCEANSIDE)", "REDFERN", "HAMMEL", "CARLETON MANOR"],
}
raw = json.loads((WORK.parent / "dl_research" / "nycha_boundaries.json").read_text(encoding="utf-8"))
byname = {r["developmen"].upper(): r for r in raw}
out = []
for boro, names in CHOSEN.items():
    for n in names:
        r = byname[n]
        g = r["the_geom"]; g = json.loads(g.replace("'", '"')) if isinstance(g, str) else g
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        rings = [[[round(la, 7), round(lo, 7)] for lo, la in p[0]] for p in polys]
        lats = [p[0] for rg in rings for p in rg]; lons = [p[1] for rg in rings for p in rg]
        out.append({"boro": boro, "name": n.title().replace("'S", "'s"), "rings": rings,
                    "bbox": [min(lats), min(lons), max(lats), max(lons)]})
(WORK / "projects_chosen.json").write_text(json.dumps(out), encoding="utf-8")
print(len(out), "projects")
