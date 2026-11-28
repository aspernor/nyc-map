"""Version 5 downloads: Rockaway blocks, parks and beaches; elevated subway lines; the five Rockaway
projects; and the upstate open country (roads, land cover, water, buildings).
Usage: fetch_v4.py <overpass url> [rev]"""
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
HW = "^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|motorway_link|trunk_link|primary_link)$"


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


tiles = [t for t in json.loads((WORK / "tiles_v4.json").read_text(encoding="utf-8")) if t.get("area") == "Rockaways"]
country = json.loads((WORK / "country.json").read_text(encoding="utf-8"))
projects = [p for p in json.loads((WORK / "projects_chosen.json").read_text(encoding="utf-8"))
            if p["name"].upper().split()[0] in ("BEACH", "OCEAN", "REDFERN", "HAMMEL", "CARLETON")]
jobs = []
for b in range(0, len(tiles), 40):
    bx = [f'{t["bbox"][0]:.6f},{t["bbox"][1]:.6f},{t["bbox"][2]:.6f},{t["bbox"][3]:.6f}' for t in tiles[b:b + 40]]
    jobs.append((f"v4b_{b // 40:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({x});' for x in bx) + "\n);\nout tags geom;"))
    jobs.append((f"v4r_{b // 40:03d}.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["highway"~"{HW}"]["tunnel"!="yes"]({x});' for x in bx) + "\n);\nout tags geom;"))
rb = "40.540,-73.945,40.612,-73.735"
jobs.append(("features_v4_rock.json", f"""[out:json][timeout:300];
(way["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({rb});
 relation["leisure"~"^(park|nature_reserve)$"]({rb});
 way["landuse"~"^(cemetery|grass|recreation_ground)$"]({rb});
 way["natural"~"^(water|wood|beach|sand|scrub)$"]({rb});
 relation["natural"="beach"]({rb}););
out tags geom;"""))
jobs.append(("subway_elevated.json", """[out:json][timeout:300];
(way["railway"~"^(subway|rail)$"]["bridge"](40.625,-74.080,40.890,-73.840);
 way["railway"="subway"]["layer"~"^[1-9]"](40.625,-74.080,40.890,-73.840););
out tags geom;"""))
pb = [f'{p["bbox"][0] - 0.0004:.6f},{p["bbox"][1] - 0.0005:.6f},{p["bbox"][2] + 0.0004:.6f},{p["bbox"][3] + 0.0005:.6f}' for p in projects]
jobs.append(("proj_b_rock.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({x});' for x in pb) + "\n);\nout tags geom;"))
s, w, n, e = country["bbox"]
ub = f"{s},{w},{n},{e}"
jobs.append(("country_roads_bldg.json", f"""[out:json][timeout:300];
(way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|track|service)$"]({ub});
 way["building"]({ub}););
out tags geom;"""))
jobs.append(("country_cover.json", f"""[out:json][timeout:300];
(way["landuse"~"^(forest|farmland|meadow|orchard|grass|residential|quarry)$"]({ub});
 way["natural"~"^(wood|water|scrub|bare_rock|wetland)$"]({ub});
 relation["natural"~"^(wood|water)$"]({ub});
 relation["landuse"="forest"]({ub});
 way["leisure"~"^(park|golf_course|nature_reserve)$"]({ub}););
out tags geom;"""))
for name, q in (reversed(jobs) if REV else jobs):
    query(q, DL_OSM / name)
    time.sleep(1)
print("v4 fetch done", flush=True)
