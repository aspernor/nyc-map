"""Download expressways for the whole map, plus buildings and streets for re-sampled blocks.
Usage: fetch_v2.py <overpass url> [rev]"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DL_OSM, WORK  # noqa: E402

URL = sys.argv[1]
REV = len(sys.argv) > 2 and sys.argv[2] == "rev"
UA = "map-preview-script/0.1"
BATCH = 40
HW = "^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|motorway_link|trunk_link|primary_link)$"


def query(q, out, tries=8):
    if out.exists() and out.stat().st_size > 100:
        return
    data = urllib.parse.urlencode({"data": q}).encode()
    for t in range(tries):
        if out.exists() and out.stat().st_size > 100:
            return
        try:
            req = urllib.request.Request(URL, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
            json.loads(body)
            out.write_bytes(body)
            print(f"ok {out.name} {len(body)/1e6:.2f} MB", flush=True)
            return
        except Exception as e:  # noqa: BLE001
            print(f"retry {out.name}: {e}", flush=True)
            time.sleep(10 * (t + 1))
    print(f"failed {out.name}", flush=True)


tiles = [t for t in json.loads((WORK / "tiles_v2.json").read_text(encoding="utf-8")) if t.get("new")]
s, w, n, e = json.loads((WORK / "real_bbox.json").read_text(encoding="utf-8"))
bb = f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"
jobs = [("expressways.json", f'[out:json][timeout:300];\nway["highway"~"^(motorway|trunk)$"]({bb});\nout tags geom;')]
for b in range(0, len(tiles), BATCH):
    part = tiles[b:b + BATCH]
    bx = [f'{t["bbox"][0]:.6f},{t["bbox"][1]:.6f},{t["bbox"][2]:.6f},{t["bbox"][3]:.6f}' for t in part]
    jobs.append((f"v2b_{b // BATCH:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({x});' for x in bx) + "\n);\nout tags geom;"))
    jobs.append((f"v2r_{b // BATCH:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["highway"~"{HW}"]["tunnel"!="yes"]({x});' for x in bx) + "\n);\nout tags geom;"))
for name, q in (reversed(jobs) if REV else jobs):
    query(q, DL_OSM / name)
    time.sleep(1)
print("v2 fetch done", flush=True)
