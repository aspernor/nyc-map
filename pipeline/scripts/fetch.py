"""Download OpenStreetMap buildings for every block sample, plus parks and bridges."""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DL_OSM, WORK  # noqa: E402

URL = "https://overpass-api.de/api/interpreter"
UA = "map-preview-script/0.1"
BATCH = 45


def query(q, out, tries=6):
    if out.exists() and out.stat().st_size > 100:
        return
    data = urllib.parse.urlencode({"data": q}).encode()
    for t in range(tries):
        try:
            req = urllib.request.Request(URL, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
            json.loads(body)  # validate
            out.write_bytes(body)
            print(f"ok {out.name} {len(body)/1e6:.1f} MB", flush=True)
            return
        except Exception as e:  # noqa: BLE001
            wait = 15 * (t + 1)
            print(f"retry {out.name} in {wait}s: {e}", flush=True)
            time.sleep(wait)
    raise SystemExit(f"failed {out.name}")


tiles = json.loads((WORK / "tiles.json").read_text())
s, w, n, e = json.loads((WORK / "real_bbox.json").read_text())
bb = f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"

query(f"""[out:json][timeout:300];
(way["bridge"]["highway"~"^(motorway|trunk|primary|secondary)$"]({bb});
 way["bridge"]["railway"~"^(rail|subway)$"]({bb}););
out tags geom;""", DL_OSM / "bridges.json")
time.sleep(3)

query(f"""[out:json][timeout:300];
(way["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({bb});
 relation["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({bb});
 way["landuse"~"^(cemetery|grass|recreation_ground)$"]({bb});
 relation["landuse"="cemetery"]({bb});
 way["natural"~"^(water|wood)$"]({bb}););
out tags geom;""", DL_OSM / "features.json")
time.sleep(3)

for b in range(0, len(tiles), BATCH):
    part = tiles[b:b + BATCH]
    stmts = "\n".join(
        f' way["building"]({t["bbox"][0]:.6f},{t["bbox"][1]:.6f},{t["bbox"][2]:.6f},{t["bbox"][3]:.6f});'
        for t in part)
    q = f"[out:json][timeout:300];\n(\n{stmts}\n);\nout tags geom;"
    query(q, DL_OSM / f"b_{b // BATCH:03d}.json")
    time.sleep(2)

print("done", flush=True)
