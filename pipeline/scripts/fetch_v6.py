"""Version 6 downloads for the trimmed New Jersey: the cliff-top estate towns (Alpine, Englewood Cliffs,
the Tenafly/Cresskill hill, Saddle River) and the Meadowlands stadium grounds.
Usage: fetch_v6.py <overpass url> [rev]"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DL_OSM  # noqa: E402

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


EST = ["40.895,-73.975,40.990,-73.905",    # Alpine, Englewood Cliffs, Tenafly and Cresskill east hill
       "40.995,-74.125,41.045,-74.075"]    # Saddle River
MEAD = "40.800,-74.090,40.825,-74.060"     # the Meadowlands stadium grounds
jobs = [
    ("v6b_estates.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["building"]({b});' for b in EST) + "\n);\nout tags geom;"),
    ("v6r_estates.json", "[out:json][timeout:300];\n(\n" + "\n".join(f' way["highway"~"{HW}"]["tunnel"!="yes"]({b});' for b in EST) + "\n);\nout tags geom;"),
    ("features_v6_estates.json", "[out:json][timeout:300];\n(\n" + "\n".join(
        f' way["leisure"~"^(park|garden|golf_course|nature_reserve)$"]({b});\n'
        f' relation["leisure"~"^(park|nature_reserve)$"]({b});\n'
        f' way["landuse"~"^(forest|grass|recreation_ground)$"]({b});\n'
        f' way["natural"~"^(water|wood)$"]({b});\n'
        f' relation["natural"="wood"]({b});' for b in EST) + "\n);\nout tags geom;"),
    ("v6_meadowlands.json", f"""[out:json][timeout:300];
(way["building"]({MEAD});
 way["amenity"="parking"]({MEAD});
 way["leisure"~"^(stadium|sports_centre)$"]({MEAD});
 way["highway"~"{HW}"]({MEAD}););
out tags geom;"""),
]
for name, q in (reversed(jobs) if REV else jobs):
    query(q, DL_OSM / name)
    time.sleep(1)
print("v6 fetch done", flush=True)
