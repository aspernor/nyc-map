"""Download buildings and streets for the new blocks (east Brooklyn and the islands), parks and
beaches for those areas, and the buildings inside each chosen housing project.
Usage: fetch_v3.py <overpass url> [rev]"""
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
PROJECTS = json.loads((WORK / "projects_chosen.json").read_text(encoding="utf-8"))


def query(q, out, tries=8):
    data = urllib.parse.urlencode({"data": q}).encode()
    for t in range(tries):
        if out.exists() and out.stat().st_size > 100:
            return
        try:
            req = urllib.request.Request(URL, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
            json.loads(body)
            if not (out.exists() and out.stat().st_size > 100):
                out.write_bytes(body)
            print(f"ok {out.name} {len(body)/1e6:.2f} MB", flush=True)
            return
        except Exception as e:  # noqa: BLE001
            print(f"retry {out.name}: {e}", flush=True)
            time.sleep(10 * (t + 1))
    print(f"failed {out.name}", flush=True)


tiles = [t for t in json.loads((WORK / "tiles_v3.json").read_text(encoding="utf-8")) if t.get("area")]
jobs = []
AREAS = {"lobe": (40.627, -73.987, 40.701, -73.853), "coney": (40.564, -74.016, 40.586, -73.928),
         "staten": (40.614, -74.171, 40.651, -74.054), "city": (40.834, -73.796, 40.861, -73.776)}
for name, (s, w, n, e) in AREAS.items():
    bb = f"{s},{w},{n},{e}"
    jobs.append((f"features_v3_{name}.json", f"""[out:json][timeout:300];
(way["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({bb});
 relation["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({bb});
 way["landuse"~"^(cemetery|grass|recreation_ground)$"]({bb});
 way["natural"~"^(water|wood|beach)$"]({bb});
 relation["natural"="beach"]({bb}););
out tags geom;"""))
pb = []
for p in PROJECTS:
    s, w, n, e = p["bbox"]
    pb.append(f'{s - 0.0004:.6f},{w - 0.0005:.6f},{n + 0.0004:.6f},{e + 0.0005:.6f}')
for b in range(0, len(pb), 18):
    jobs.append((f"proj_b_{b // 18:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({x});' for x in pb[b:b + 18]) + "\n);\nout tags geom;"))
for b in range(0, len(tiles), BATCH):
    bx = [f'{t["bbox"][0]:.6f},{t["bbox"][1]:.6f},{t["bbox"][2]:.6f},{t["bbox"][3]:.6f}' for t in tiles[b:b + BATCH]]
    jobs.append((f"v3b_{b // BATCH:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({x});' for x in bx) + "\n);\nout tags geom;"))
    jobs.append((f"v3r_{b // BATCH:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["highway"~"{HW}"]["tunnel"!="yes"]({x});' for x in bx) + "\n);\nout tags geom;"))
for name, q in (reversed(jobs) if REV else jobs):
    query(q, DL_OSM / name)
    time.sleep(1)
print("v3 fetch done", flush=True)
