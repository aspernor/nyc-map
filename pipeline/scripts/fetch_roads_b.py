"""Download OpenStreetMap streets inside every block sample (uses a second Overpass server)."""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DL_OSM, WORK  # noqa: E402

URLS = sys.argv[1].split(",") if len(sys.argv) > 1 else ["https://overpass.kumi.systems/api/interpreter", "https://overpass-api.de/api/interpreter"]
REVERSE = len(sys.argv) > 2 and sys.argv[2] == "rev"
UA = "map-preview-script/0.1"
BATCH = 45


def query(q, out, tries=8):
    if out.exists() and out.stat().st_size > 100:
        return
    data = urllib.parse.urlencode({"data": q}).encode()
    for t in range(tries):
        url = URLS[t % len(URLS)]
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
            json.loads(body)
            out.write_bytes(body)
            print(f"ok {out.name} {len(body)/1e6:.1f} MB", flush=True)
            return
        except Exception as e:  # noqa: BLE001
            wait = 10 * (t + 1)
            print(f"retry {out.name} in {wait}s: {e}", flush=True)
            time.sleep(wait)
    raise SystemExit(f"failed {out.name}")


tiles = json.loads((WORK / "tiles.json").read_text())
HW = "^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|motorway_link|trunk_link|primary_link)$"
order = list(range(0, len(tiles), BATCH))
for b in (reversed(order) if REVERSE else order):
    part = tiles[b:b + BATCH]
    stmts = "\n".join(
        f' way["highway"~"{HW}"]["tunnel"!="yes"]({t["bbox"][0]:.6f},{t["bbox"][1]:.6f},{t["bbox"][2]:.6f},{t["bbox"][3]:.6f});'
        for t in part)
    q = f"[out:json][timeout:300];\n(\n{stmts}\n);\nout tags geom;"
    query(q, DL_OSM / f"r_{b // BATCH:03d}.json")
    time.sleep(1)
print("roads done", flush=True)
